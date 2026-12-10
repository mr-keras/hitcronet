"""One request, its native objects, callback instances and completion future."""

import ctypes
import queue
import threading
import time
from concurrent.futures import Future

from . import _callbacks as CB
from ._timeouts import PhaseTimeout
from ._native import decode
from .exceptions import RequestCancelled, RequestError, RequestTimeout, TooManyRedirects
from .response import Response


class Request:
    """All mutable native state is confined to the executor thread."""

    def __init__(self, core, method, url, headers, timeout, follow_redirects, max_redirects,
                 body=None, stream=False):
        self.core = core
        self.native = core.native
        self.executor = core.executor
        self.method, self.url, self.headers = method, url, headers
        self.follow_redirects, self.max_redirects = follow_redirects, max_redirects
        self.future = Future()
        self.ready = Future()
        self.body, self.streaming = body, stream
        self._stream_queue = queue.Queue()
        self._stream_response = None
        self._upload = None
        self._upload_callbacks = []
        self._upload_remaining = body.length if body else 0
        self.state = "CREATED"
        self._request = self._params = self._callback = self._owned_buffer = None
        self._callbacks = []
        self._chunks = []
        self._started = self._terminal = False
        self._cancel_error = None
        self._redirects = 0
        self._result = self._error = None
        self._phase_timeout = timeout if isinstance(timeout, PhaseTimeout) else None
        if self._phase_timeout:
            timeout = self._phase_timeout.connect
        self._deadline = None if timeout is None or self._phase_timeout else time.monotonic() + timeout
        self._timer = None if timeout is None else threading.Timer(timeout, self.cancel, (
            RequestTimeout("Request deadline exceeded", url=url),))
        if self._timer is not None:
            self._timer.daemon = True

    def start(self):
        if self._timer is not None:
            self._timer.start()
        try:
            self.executor.submit(self._start)
        except BaseException:
            if self._timer is not None:
                self._timer.cancel()
            raise

    def cancel(self, error=None):
        if self.future.done():
            return
        try:
            self.executor.submit(self._cancel, error or RequestCancelled("Request cancelled", url=self.url))
        except RuntimeError:
            # The executor may close after the completed-future check.
            if not self.future.done():
                raise

    def _new(self, name):
        pointer = getattr(self.native, name)()
        if not pointer:
            raise RequestError(f"Cronet_{name} returned NULL", url=self.url)
        return pointer

    def _check(self, code, operation):
        if code != 0:
            raise RequestError(f"{operation} failed (Cronet_RESULT={code})", url=self.url, code=code)

    def _wrap(self, callback_type, handler, terminal=False):
        def callback(*args):
            try:
                handler(*args)
            except BaseException as exc:
                error = RequestError(f"Request callback failed: {exc}", url=self.url)
                error.__cause__ = exc
                if terminal:
                    self._finish(error=self._cancel_error or error)
                else:
                    self._cancel(error)
        return callback_type(callback)

    def _start(self):
        if self._terminal:
            return
        try:
            if self._deadline_expired():
                self._finish(error=RequestTimeout("Request deadline exceeded", url=self.url))
                return
            self._request = self._new("UrlRequest_Create")
            self._params = self._new("UrlRequestParams_Create")
            self.native.UrlRequestParams_http_method_set(self._params, self.method.encode("ascii"))
            if self.body is not None:
                self._setup_upload()
            for name, value in self.headers:
                header = self._new("HttpHeader_Create")
                try:
                    self.native.HttpHeader_name_set(header, name.encode("ascii"))
                    self.native.HttpHeader_value_set(header, value.encode("utf-8"))
                    # The generated params API copies the header value.
                    self.native.UrlRequestParams_request_headers_add(self._params, header)
                finally:
                    self.native.HttpHeader_Destroy(header)
            self._callbacks = [
                self._wrap(CB.OnRedirectReceived, self._on_redirect),
                self._wrap(CB.OnResponseStarted, self._on_response),
                self._wrap(CB.OnReadCompleted, self._on_read),
                self._wrap(CB.OnSucceeded, self._on_succeeded, terminal=True),
                self._wrap(CB.OnFailed, self._on_failed, terminal=True),
                self._wrap(CB.OnCanceled, self._on_canceled, terminal=True),
            ]
            self._callback = self.native.UrlRequestCallback_CreateWith(*self._callbacks)
            if not self._callback:
                raise RequestError("Cronet_UrlRequestCallback_CreateWith returned NULL", url=self.url)
            self._check(self.native.UrlRequest_InitWithParams(
                self._request, self.core.engine, self.url.encode("utf-8"), self._params,
                self._callback, self.executor.native_handle), "InitWithParams")
            self._check(self.native.UrlRequest_Start(self._request), "Start")
            self._started = True
            self.state = "STARTED"
        except BaseException as exc:
            self._finish(error=exc)

    def _deadline_expired(self):
        return self._deadline is not None and time.monotonic() >= self._deadline

    def _setup_upload(self):
        if not self.native.supports_upload:
            raise RequestError("This Cronet library does not export upload APIs", url=self.url)
        self.body.rewind()

        def read(_provider, sink, buffer):
            try:
                size = min(self.native.Buffer_GetSize(buffer), self._upload_remaining)
                data = self.body.source.read(size)
                if not isinstance(data, bytes) or len(data) > size or (not data and size):
                    raise ValueError("Upload source must return bytes and cannot end before its declared length")
                ctypes.memmove(self.native.Buffer_GetData(buffer), data, len(data))
                self._upload_remaining -= len(data)
                # final_chunk is only valid for unknown-length uploads.
                self.native.UploadDataSink_OnReadSucceeded(sink, len(data), False)
            except BaseException as exc:
                self.native.UploadDataSink_OnReadError(sink, str(exc).encode("utf-8", "replace"))

        def rewind(_provider, sink):
            try:
                self.body.rewind()
                self._upload_remaining = self.body.length
                self.native.UploadDataSink_OnRewindSucceeded(sink)
            except BaseException as exc:
                self.native.UploadDataSink_OnRewindError(sink, str(exc).encode("utf-8", "replace"))

        self._upload_callbacks = [CB.UploadLength(lambda _: self.body.length), CB.UploadRead(read),
                                  CB.UploadRewind(rewind), CB.UploadClose(lambda _: None)]
        self._upload = self.native.UploadDataProvider_CreateWith(*self._upload_callbacks)
        if not self._upload:
            raise RequestError("Cannot allocate upload provider", url=self.url)
        self.native.UrlRequestParams_upload_data_provider_set(self._params, self._upload)
        self.native.UrlRequestParams_upload_data_provider_executor_set(self._params, self.executor.native_handle)

    def _interrupted(self):
        if self._terminal or self._cancel_error is not None:
            return True
        if self._deadline_expired():
            self._cancel(RequestTimeout("Request deadline exceeded", url=self.url))
            return True
        return False

    def _cancel(self, error):
        if self._terminal or self._cancel_error is not None:
            return
        self._cancel_error = error
        if self._started:
            # Cancel is asynchronous; keep all objects until its terminal callback.
            self.native.UrlRequest_Cancel(self._request)
        else:
            self._finish(error=error)

    def _on_redirect(self, _callback, _request, info, _location):
        if self._interrupted():
            return
        if not self.follow_redirects:
            # A paused redirect is not terminal. Copy the response, then cancel
            # the native request; expose the copied response after OnCanceled.
            self._result = self._response(info)
            self._result._redirect_url = decode(_location)
            self._cancel(RequestCancelled("Redirect not followed", url=self.url))
            return
        self._redirects += 1
        if self._redirects > self.max_redirects:
            self._cancel(TooManyRedirects("Redirect limit exceeded", url=self.url))
            return
        self._check(self.native.UrlRequest_FollowRedirect(self._request), "FollowRedirect")

    def _stop_phase_timer(self):
        if self._phase_timeout and self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _on_response(self, _callback, _request, _info):
        self._stop_phase_timer()
        if self._interrupted():
            return
        self.state = "READING"
        self._owned_buffer = self._new("Buffer_Create")
        self.native.Buffer_InitWithAlloc(self._owned_buffer, self.core.buffer_size)
        if not self.native.Buffer_GetData(self._owned_buffer):
            raise RequestError("Cannot allocate response buffer", url=self.url)
        if self.streaming:
            self._stream_response = self._response(_info)
            self._stream_response._stream = self
            self.ready.set_result(self._stream_response)
        else:
            self._read()

    def stream_next(self):
        """Called by a single response consumer; one native read at a time."""
        if self.future.done():
            self.future.result()
            return None
        self.executor.submit(self._stream_read)
        item = self._stream_queue.get()
        if isinstance(item, BaseException):
            raise item
        return item

    def _stream_read(self):
        if self._terminal or self._interrupted():
            return
        try:
            self._read()
        except BaseException as exc:
            self._cancel(exc)

    def _read(self):
        if self._phase_timeout and self._phase_timeout.read is not None:
            self._stop_phase_timer()
            self._timer = threading.Timer(self._phase_timeout.read, self.cancel, (
                RequestTimeout("Read deadline exceeded", url=self.url),))
            self._timer.daemon = True
            self._timer.start()
        buffer = self._owned_buffer
        # Read transfers ownership to Cronet. OnReadCompleted transfers it back;
        # on success/failure/cancellation Cronet destroys its outstanding buffer.
        self._owned_buffer = None
        self._check(self.native.UrlRequest_Read(self._request, buffer), "Read")

    def _on_read(self, _callback, _request, _info, buffer, size):
        self._stop_phase_timer()
        self._owned_buffer = buffer
        if self._interrupted():
            return
        if size > self.native.Buffer_GetSize(buffer):
            raise RequestError("Cronet returned an invalid buffer length", url=self.url)
        data = ctypes.string_at(self.native.Buffer_GetData(buffer), size)
        if self.streaming:
            self._stream_queue.put(data)
        else:
            self._chunks.append(data)
            self._read()

    def _response(self, info):
        headers = []
        for index in range(self.native.UrlResponseInfo_all_headers_list_size(info)):
            header = self.native.UrlResponseInfo_all_headers_list_at(info, index)
            headers.append((decode(self.native.HttpHeader_name_get(header)),
                            decode(self.native.HttpHeader_value_get(header))))
        return Response(
            url=decode(self.native.UrlResponseInfo_url_get(info)),
            status_code=self.native.UrlResponseInfo_http_status_code_get(info),
            headers=tuple(headers), content=b"".join(self._chunks),
            reason=decode(self.native.UrlResponseInfo_http_status_text_get(info)),
            protocol=decode(self.native.UrlResponseInfo_negotiated_protocol_get(info)),
        )

    def _terminal_error(self):
        if self._cancel_error is not None:
            return self._cancel_error
        if self._deadline_expired():
            return RequestTimeout("Request deadline exceeded", url=self.url)
        return None

    def _on_succeeded(self, _callback, _request, info):
        error = self._terminal_error()
        self._finish(result=None if error else self._stream_response or self._response(info), error=error)

    def _on_failed(self, _callback, _request, _info, error):
        code = self.native.Error_error_code_get(error)
        error_type = RequestTimeout if code in (4, 6) else RequestError
        self._finish(error=self._terminal_error() or error_type(
            decode(self.native.Error_message_get(error)), url=self.url, code=code,
            internal_code=self.native.Error_internal_error_code_get(error)))

    def _on_canceled(self, _callback, _request, _info):
        if self._result is not None:
            self._finish(result=self._result)
        else:
            self._finish(error=self._terminal_error() or RequestCancelled("Request cancelled", url=self.url))

    def _finish(self, result=None, error=None):
        if self._terminal:
            return
        self._terminal = True
        self._result, self._error = result, error
        self.state = ("SUCCEEDED" if error is None else
                      "CANCELLED" if isinstance(error, RequestCancelled) else "FAILED")
        if self._timer is not None:
            self._timer.cancel()
        # Queue cleanup so the current native Runnable has returned and been
        # destroyed before we release callback instances or report completion.
        self.executor.submit(self._cleanup)

    def _cleanup(self):
        try:
            for attr, destroy in (
                ("_request", self.native.UrlRequest_Destroy),
                ("_owned_buffer", self.native.Buffer_Destroy),
                ("_params", self.native.UrlRequestParams_Destroy),
                ("_callback", self.native.UrlRequestCallback_Destroy),
            ):
                pointer = getattr(self, attr)
                if pointer:
                    destroy(pointer)
                    setattr(self, attr, None)
            self._callbacks.clear()
            self._chunks.clear()
            if self._upload:
                self.native.UploadDataProvider_Destroy(self._upload)
                self._upload = None
            self._upload_callbacks.clear()
        finally:
            self.core.request_finished(self)
            if self._error is not None:
                self.future.set_exception(self._error)
                if not self.ready.done():
                    self.ready.set_exception(self._error)
            else:
                self.future.set_result(self._result)
                if not self.ready.done():
                    self.ready.set_result(self._result)
            self._stream_queue.put(self._error)
