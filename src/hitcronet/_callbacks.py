"""C callback *types*. Instances belong to their executor or request."""

from ctypes import CFUNCTYPE, c_char_p, c_int64, c_uint64, c_void_p

Execute = CFUNCTYPE(None, c_void_p, c_void_p)
OnRedirectReceived = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p, c_char_p)
OnResponseStarted = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)
OnReadCompleted = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p, c_void_p, c_uint64)
OnSucceeded = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)
OnFailed = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p, c_void_p)
OnCanceled = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)
UploadLength = CFUNCTYPE(c_int64, c_void_p)
UploadRead = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)
UploadRewind = CFUNCTYPE(None, c_void_p, c_void_p)
UploadClose = CFUNCTYPE(None, c_void_p)
