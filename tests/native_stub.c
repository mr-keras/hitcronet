/* Deterministic C ABI test double, NOT an HTTP implementation.
 * Every allocated object is counted. Pending callbacks keep native request
 * references, detecting destruction before queued Runnable return. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static int objects;
static int engines_started;
static int shutdown_failures;
static int start_failures;
static int callback_depth;
static int active_runnables;
static int allocation_failure;
static void *alloc(size_t size) {
    if (allocation_failure) { allocation_failure = 0; return NULL; }
    void *p = calloc(1, size); assert(p); objects++; return p;
}
static void release(void *p) { assert(p); objects--; free(p); }
int Stub_objects(void) { return objects; }
int Stub_engines_started(void) { return engines_started; }
void Stub_fail_shutdown(void) { shutdown_failures++; }
void Stub_fail_start(void) { start_failures++; }
void Stub_fail_allocation(void) { allocation_failure = 1; }

typedef struct { int unused; } Engine;
typedef struct { bool check; } EngineParams;
void *Cronet_Engine_Create(void) { return alloc(sizeof(Engine)); }
void Cronet_Engine_Destroy(void *p) { release(p); }
void *Cronet_EngineParams_Create(void) { return alloc(sizeof(EngineParams)); }
void Cronet_EngineParams_Destroy(void *p) { release(p); }
void Cronet_EngineParams_enable_check_result_set(EngineParams *p, bool value) { p->check = value; }
void Cronet_EngineParams_user_agent_set(void *p, const char *s) { (void)p; (void)s; }
void Cronet_EngineParams_accept_language_set(void *p, const char *s) { (void)p; (void)s; }
void Cronet_EngineParams_enable_quic_set(void *p, bool v) { (void)p; (void)v; }
void Cronet_EngineParams_enable_http2_set(void *p, bool v) { (void)p; (void)v; }
void Cronet_EngineParams_enable_brotli_set(void *p, bool v) { (void)p; (void)v; }
void Cronet_EngineParams_http_cache_mode_set(void *p, int32_t v) { (void)p; (void)v; }
int32_t Cronet_Engine_StartWithParams(void *p, EngineParams *params) {
    (void)p; assert(!params->check);
    if (start_failures) { start_failures--; return -1; }
    engines_started++; return 0;
}
int32_t Cronet_Engine_Shutdown(void *p) {
    (void)p; assert(!callback_depth); assert(!active_runnables);
    if (shutdown_failures) { shutdown_failures--; return -1; }
    return 0;
}

typedef struct Executor Executor;
typedef struct Request Request;
typedef struct Buffer Buffer;
typedef struct Runnable Runnable;
typedef void (*Execute)(Executor *, Runnable *);
struct Executor { Execute execute; };
struct Buffer { char *data; uint64_t size; bool transferred; };
typedef struct {
    void (*redirect)(void *, void *, void *, const char *);
    void (*response)(void *, void *, void *);
    void (*read)(void *, void *, void *, void *, uint64_t);
    void (*success)(void *, void *, void *);
    void (*failure)(void *, void *, void *, void *);
    void (*cancel)(void *, void *, void *);
} Callbacks;
typedef struct { char *name; char *value; } Header;
typedef struct {
    int64_t (*length)(void *);
    void (*read)(void *, void *, void *);
    void (*rewind)(void *, void *);
    void (*close)(void *);
} Provider;
typedef struct { char *method; Header *headers[32]; int count; Provider *upload; } Params;
struct Request {
    Executor *executor;
    Callbacks *callbacks;
    Params *params;
    char *url;
    size_t offset;
    int status;
    int pending;
    bool cancelled;
    bool done;
    bool started;
    char *uploaded;
    uint64_t uploaded_size;
    Buffer *pending_read;
};
struct Runnable { Request *request; Buffer *buffer; int event; uint64_t size; };

void *Cronet_Executor_CreateWith(Execute execute) {
    Executor *e = alloc(sizeof(*e)); if (e) e->execute = execute; return e;
}
void Cronet_Executor_Destroy(void *p) { assert(!active_runnables); release(p); }
static void post(Request *r, int event, Buffer *buffer, uint64_t size) {
    Runnable *task = alloc(sizeof(*task)); assert(task);
    task->request = r; task->event = event; task->buffer = buffer; task->size = size;
    r->pending++; active_runnables++;
    r->executor->execute(r->executor, task);
}
void *Cronet_Buffer_Create(void) { return alloc(sizeof(Buffer)); }
void Cronet_Buffer_InitWithAlloc(Buffer *b, uint64_t size) {
    b->size = size; b->data = malloc((size_t)size); assert(b->data);
}
void Cronet_Buffer_Destroy(Buffer *b) {
    assert(!b->transferred); free(b->data); release(b);
}
void *Cronet_Buffer_GetData(Buffer *b) { assert(!b->transferred); return b->data; }
uint64_t Cronet_Buffer_GetSize(Buffer *b) { assert(!b->transferred); return b->size; }
typedef struct { Request *request; Buffer *buffer; bool failed; } Sink;
void *Cronet_UploadDataProvider_CreateWith(int64_t (*length)(void *),
    void (*read)(void *, void *, void *), void (*rewind)(void *, void *),
    void (*close)(void *)) {
    Provider *p = alloc(sizeof(*p)); if (!p) return NULL;
    p->length=length; p->read=read; p->rewind=rewind; p->close=close; return p;
}
void Cronet_UploadDataProvider_Destroy(void *p) { release(p); }
void Cronet_UrlRequestParams_upload_data_provider_set(Params *p, Provider *v) { p->upload=v; }
void Cronet_UrlRequestParams_upload_data_provider_executor_set(void *p, void *v) { (void)p; (void)v; }
void Cronet_UploadDataSink_OnReadSucceeded(Sink *s, uint64_t size, bool final) {
    assert(!final); assert(size <= s->buffer->size);
    memcpy(s->request->uploaded+s->request->uploaded_size, s->buffer->data, (size_t)size);
    s->request->uploaded_size+=size;
}
void Cronet_UploadDataSink_OnReadError(Sink *s, const char *message) { (void)message; s->failed=true; }
void Cronet_UploadDataSink_OnRewindSucceeded(void *s) { (void)s; }
void Cronet_UploadDataSink_OnRewindError(Sink *s, const char *message) { (void)message; s->failed=true; }
static void discard_buffer(Runnable *t) {
    if (t->buffer) {
        t->buffer->transferred = false;
        Cronet_Buffer_Destroy(t->buffer); t->buffer = NULL;
    }
}
void Cronet_Runnable_Run(Runnable *t) {
    Request *r = t->request;
    if (r->done || (r->cancelled && t->event != 5)) { discard_buffer(t); return; }
    callback_depth++;
    switch (t->event) {
    case 0: r->callbacks->redirect(r->callbacks, r, r,
        strstr(r->url,"/redirect-loop") ? r->url : "https://stub/final"); break;
    case 1: r->callbacks->response(r->callbacks, r, r); break;
    case 2: {
        Buffer *b = t->buffer; t->buffer = NULL; b->transferred = false;
        r->callbacks->read(r->callbacks, r, r, b, t->size); break;
    }
    case 3: discard_buffer(t); r->done = true; r->callbacks->success(r->callbacks, r, r); break;
    case 4: discard_buffer(t); r->done = true; r->callbacks->failure(r->callbacks, r, r, r); break;
    case 5:
        if (r->pending_read) {
            r->pending_read->transferred = false;
            Cronet_Buffer_Destroy(r->pending_read); r->pending_read = NULL;
        }
        r->done = true; r->callbacks->cancel(r->callbacks, r, r); break;
    }
    callback_depth--;
}
void Cronet_Runnable_Destroy(Runnable *t) {
    discard_buffer(t); t->request->pending--; active_runnables--; release(t);
}
void *Cronet_UrlRequestCallback_CreateWith(
    void (*redirect)(void *, void *, void *, const char *),
    void (*response)(void *, void *, void *),
    void (*read)(void *, void *, void *, void *, uint64_t),
    void (*success)(void *, void *, void *),
    void (*failure)(void *, void *, void *, void *),
    void (*cancel)(void *, void *, void *)) {
    Callbacks *c = alloc(sizeof(*c)); if (!c) return NULL;
    c->redirect=redirect; c->response=response; c->read=read;
    c->success=success; c->failure=failure; c->cancel=cancel;
    return c;
}
void Cronet_UrlRequestCallback_Destroy(void *p) { assert(!callback_depth); release(p); }
void *Cronet_HttpHeader_Create(void) { return alloc(sizeof(Header)); }
void Cronet_HttpHeader_name_set(Header *h, const char *v) { free(h->name); h->name = strdup(v); }
void Cronet_HttpHeader_value_set(Header *h, const char *v) { free(h->value); h->value = strdup(v); }
const char *Cronet_HttpHeader_name_get(Header *h) { return h->name; }
const char *Cronet_HttpHeader_value_get(Header *h) { return h->value; }
void Cronet_HttpHeader_Destroy(Header *h) { free(h->name); free(h->value); release(h); }
void *Cronet_UrlRequestParams_Create(void) { return alloc(sizeof(Params)); }
void Cronet_UrlRequestParams_http_method_set(Params *p, const char *m) { p->method = strdup(m); }
void Cronet_UrlRequestParams_request_headers_add(Params *p, Header *h) {
    assert(p->count < 32); Header *copy = Cronet_HttpHeader_Create();
    Cronet_HttpHeader_name_set(copy,h->name); Cronet_HttpHeader_value_set(copy,h->value);
    p->headers[p->count++] = copy;
}
void Cronet_UrlRequestParams_Destroy(Params *p) {
    for (int i=0; i<p->count; i++) Cronet_HttpHeader_Destroy(p->headers[i]);
    free(p->method); release(p);
}
void *Cronet_UrlRequest_Create(void) { return alloc(sizeof(Request)); }
int32_t Cronet_UrlRequest_InitWithParams(Request *r, void *engine, const char *url,
                                       Params *p, Callbacks *c, Executor *e) {
    (void)engine; r->url = strdup(url); r->params=p; r->callbacks=c; r->executor=e;
    r->status = strstr(url,"/404") ? 404 : strstr(url,"/redirect") ? 302 : 200;
    return strstr(url,"/init-error") ? -100 : 0;
}
int32_t Cronet_UrlRequest_Start(Request *r) {
    if (strstr(r->url,"/start-error")) return -200;
    r->started = true;
    if (r->params->upload) {
        Provider *p = r->params->upload;
        int64_t length = p->length(p); assert(length >= 0);
        r->uploaded = malloc((size_t)length+1); assert(r->uploaded);
        Buffer *b = Cronet_Buffer_Create(); Cronet_Buffer_InitWithAlloc(b,7);
        Sink s = {r,b,false};
        while (r->uploaded_size < (uint64_t)length && !s.failed) {
            uint64_t before = r->uploaded_size;
            p->read(p,&s,b);
            assert(s.failed || before < r->uploaded_size);
        }
        Cronet_Buffer_Destroy(b); p->close(p);
        if (s.failed) { post(r,4,NULL,0); return 0; }
    }
    if (strstr(r->url,"/hang")) return 0;
    post(r, strstr(r->url,"/redirect") ? 0 : strstr(r->url,"/fail") ? 4 : 1, NULL, 0);
    return 0;
}
int32_t Cronet_UrlRequest_FollowRedirect(Request *r) {
    if (strstr(r->url,"/redirect-loop")) { post(r,0,NULL,0); return 0; }
    free(r->url); r->url=strdup("https://stub/final"); r->status=200;
    post(r,1,NULL,0); return 0;
}
int32_t Cronet_UrlRequest_Read(Request *r, Buffer *b) {
    assert(!b->transferred); b->transferred=true;
    if (strstr(r->url,"/read-hang")) {
        /* Keep the read pending without reporting progress. Cancellation owns
         * releasing the transferred buffer before the terminal callback. */
        assert(!r->pending_read); r->pending_read = b; return 0;
    }
    if (strstr(r->url,"/read-fail")) { post(r,4,b,0); return 0; }
    const char *body = "{\"hello\":\"world\"}";
    if (strstr(r->url,"/echo")) {
        body = r->params->count ? r->params->headers[0]->value : r->params->method;
    }
    size_t length = strstr(r->url,"/empty") || !strcmp(r->params->method,"HEAD") ? 0 : strlen(body);
    if (strstr(r->url,"/upload")) { body=r->uploaded ? r->uploaded : ""; length=(size_t)r->uploaded_size; }
    if (r->offset == length) { post(r,3,b,0); return 0; }
    uint64_t size = length - r->offset; if (size > b->size) size=b->size;
    memcpy(b->data,body+r->offset,(size_t)size); r->offset+=(size_t)size;
    post(r,2,b,size); return 0;
}
void Cronet_UrlRequest_Cancel(Request *r) {
    if (r->done || r->cancelled || !r->started) return;
    r->cancelled=true; post(r,5,NULL,0);
}
void Cronet_UrlRequest_Destroy(Request *r) {
    assert(!callback_depth); assert(!r->pending); assert(!r->started || r->done);
    assert(!r->pending_read);
    free(r->uploaded); free(r->url); release(r);
}
const char *Cronet_UrlResponseInfo_url_get(Request *r) { return r->url; }
int32_t Cronet_UrlResponseInfo_http_status_code_get(Request *r) { return r->status; }
const char *Cronet_UrlResponseInfo_http_status_text_get(Request *r) {
    return r->status==404 ? "Not Found" : r->status==302 ? "Found" : "OK";
}
uint32_t Cronet_UrlResponseInfo_all_headers_list_size(void *r) { (void)r; return 3; }
void *Cronet_UrlResponseInfo_all_headers_list_at(void *r, uint32_t i) {
    (void)r;
    static Header headers[] = {{"Content-Type","application/json; charset=utf-8"},
                               {"Set-Cookie","a=1"},{"Set-Cookie","b=2"}};
    assert(i<3); return &headers[i];
}
const char *Cronet_UrlResponseInfo_negotiated_protocol_get(void *r) { (void)r; return "h2"; }
int32_t Cronet_Error_error_code_get(Request *r) { return strstr(r->url,"/fail-timeout") ? 4 : 7; }
const char *Cronet_Error_message_get(void *r) { (void)r; return "stub transport error"; }
int32_t Cronet_Error_internal_error_code_get(void *r) { (void)r; return -102; }
