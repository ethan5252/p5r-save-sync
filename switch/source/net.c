#include "net.h"

#include <curl/curl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>

#define HTTP_TIMEOUT_SECONDS 120L
#define MAX_MEMORY_RESPONSE (2 * 1024 * 1024)

typedef struct {
    char *data;
    size_t len;
    size_t cap;
    int too_big;
} membuf;

static void seterr(char *err, size_t errlen, const char *fmt, ...)
{
    va_list ap;
    if (!err || errlen == 0) {
        return;
    }
    va_start(ap, fmt);
    vsnprintf(err, errlen, fmt, ap);
    va_end(ap);
}

void p5r_headers_clear(p5r_headers *headers)
{
    if (headers) {
        memset(headers, 0, sizeof(*headers));
    }
}

static size_t write_memory(char *ptr, size_t size, size_t nmemb, void *userdata)
{
    membuf *buffer = (membuf *)userdata;
    size_t bytes = size * nmemb;
    char *grown;

    if (buffer->len + bytes > MAX_MEMORY_RESPONSE) {
        buffer->too_big = 1;
        return 0;
    }
    if (buffer->len + bytes + 1 > buffer->cap) {
        size_t cap = buffer->cap ? buffer->cap * 2 : 4096;
        while (cap < buffer->len + bytes + 1) {
            cap *= 2;
        }
        grown = realloc(buffer->data, cap);
        if (!grown) {
            return 0;
        }
        buffer->data = grown;
        buffer->cap = cap;
    }
    memcpy(buffer->data + buffer->len, ptr, bytes);
    buffer->len += bytes;
    buffer->data[buffer->len] = '\0';
    return bytes;
}

static void copy_value(char *target, size_t target_size, const char *value,
                       size_t value_len)
{
    if (value_len >= target_size) {
        value_len = target_size - 1;
    }
    memcpy(target, value, value_len);
    target[value_len] = '\0';
}

static size_t read_header(char *buffer, size_t size, size_t nitems, void *userdata)
{
    p5r_headers *headers = (p5r_headers *)userdata;
    size_t len = size * nitems;
    const char *colon;
    const char *name;
    const char *value;
    size_t name_len;
    size_t value_len;
    char text[1024];

    if (!headers || len < 8 || strncasecmp(buffer, "X-P5R-", 6) != 0) {
        return len;
    }
    colon = memchr(buffer, ':', len);
    if (!colon) {
        return len;
    }
    name = buffer + 6;
    name_len = (size_t)(colon - name);
    value = colon + 1;
    while (value < buffer + len && (*value == ' ' || *value == '\t')) {
        value++;
    }
    value_len = (size_t)((buffer + len) - value);
    while (value_len > 0 &&
           (value[value_len - 1] == '\r' || value[value_len - 1] == '\n' ||
            value[value_len - 1] == ' ')) {
        value_len--;
    }
    if (value_len >= sizeof(text)) {
        value_len = sizeof(text) - 1;
    }
    memcpy(text, value, value_len);
    text[value_len] = '\0';

    if (name_len == 8 && strncasecmp(name, "snapshot", 8) == 0) {
        copy_value(headers->snapshot, sizeof(headers->snapshot), text,
                   value_len);
    } else if (name_len == 6 && strncasecmp(name, "origin", 6) == 0) {
        copy_value(headers->origin, sizeof(headers->origin), text, value_len);
    } else if (name_len == 6 && strncasecmp(name, "reason", 6) == 0) {
        copy_value(headers->reason, sizeof(headers->reason), text, value_len);
    } else if (name_len == 5 && strncasecmp(name, "apply", 5) == 0) {
        copy_value(headers->apply, sizeof(headers->apply), text, value_len);
    } else if (name_len == 7 && strncasecmp(name, "missing", 7) == 0) {
        copy_value(headers->missing, sizeof(headers->missing), text, value_len);
    } else if (name_len == 7 && strncasecmp(name, "created", 7) == 0) {
        headers->created = strtoll(text, NULL, 10);
    }
    return len;
}

static CURL *make_handle(const p5r_config *config, const char *path,
                         struct curl_slist **out_headers, char *err,
                         size_t errlen)
{
    char url[512];
    char token_header[192];
    CURL *curl;
    struct curl_slist *headers = NULL;

    if (snprintf(url, sizeof(url), "http://%s:%d%s", config->server,
                 config->port, path) >= (int)sizeof(url)) {
        seterr(err, errlen, "request URL is too long");
        return NULL;
    }

    curl = curl_easy_init();
    if (!curl) {
        seterr(err, errlen, "cannot create an HTTP handle");
        return NULL;
    }

    snprintf(token_header, sizeof(token_header), "X-P5R-Token: %s",
             config->token);
    headers = curl_slist_append(headers, token_header);
    headers = curl_slist_append(headers, "Expect:");
    headers = curl_slist_append(headers, "X-P5R-Client: switch/1.0.0");

    curl_easy_setopt(curl, CURLOPT_URL, url);
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 5L);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, HTTP_TIMEOUT_SECONDS);
    curl_easy_setopt(curl, CURLOPT_USERAGENT, "p5r-sync/1.0.0 (switch)");
    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 0L);

    *out_headers = headers;
    return curl;
}

static void finish(CURL *curl, struct curl_slist *headers)
{
    curl_easy_cleanup(curl);
    curl_slist_free_all(headers);
}

int p5r_http_init(char *err, size_t errlen)
{
    if (curl_global_init(CURL_GLOBAL_DEFAULT) != CURLE_OK) {
        seterr(err, errlen, "cannot initialise curl");
        return -1;
    }
    return 0;
}

void p5r_http_exit(void)
{
    curl_global_cleanup();
}

int p5r_http_get(const p5r_config *config, const char *path, char **body,
                 size_t *body_len, int *status, p5r_headers *headers,
                 char *err, size_t errlen)
{
    CURL *curl;
    struct curl_slist *header_list = NULL;
    CURLcode result;
    long code = 0;
    membuf buffer = {0};
    p5r_headers scratch;

    if (!headers) {
        headers = &scratch;
    }
    p5r_headers_clear(headers);

    curl = make_handle(config, path, &header_list, err, errlen);
    if (!curl) {
        return -1;
    }
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, write_memory);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &buffer);
    curl_easy_setopt(curl, CURLOPT_HEADERFUNCTION, read_header);
    curl_easy_setopt(curl, CURLOPT_HEADERDATA, headers);

    result = curl_easy_perform(curl);
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
    finish(curl, header_list);

    if (result != CURLE_OK) {
        if (buffer.too_big) {
            seterr(err, errlen, "the PC sent a response that is too large");
        } else {
            seterr(err, errlen, "%s", curl_easy_strerror(result));
        }
        free(buffer.data);
        return -1;
    }
    *body = buffer.data;
    *body_len = buffer.len;
    *status = (int)code;
    return 0;
}

int p5r_http_get_file(const p5r_config *config, const char *path,
                      const char *target, int *status, p5r_headers *headers,
                      char *err, size_t errlen)
{
    CURL *curl;
    struct curl_slist *header_list = NULL;
    CURLcode result;
    long code = 0;
    FILE *file;
    p5r_headers scratch;

    if (!headers) {
        headers = &scratch;
    }
    p5r_headers_clear(headers);

    file = fopen(target, "wb");
    if (!file) {
        seterr(err, errlen, "cannot write %s", target);
        return -1;
    }

    curl = make_handle(config, path, &header_list, err, errlen);
    if (!curl) {
        fclose(file);
        remove(target);
        return -1;
    }
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, file);
    curl_easy_setopt(curl, CURLOPT_HEADERFUNCTION, read_header);
    curl_easy_setopt(curl, CURLOPT_HEADERDATA, headers);

    result = curl_easy_perform(curl);
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
    finish(curl, header_list);
    if (fclose(file) != 0 && result == CURLE_OK) {
        result = CURLE_WRITE_ERROR;
    }

    if (result != CURLE_OK) {
        seterr(err, errlen, "%s", curl_easy_strerror(result));
        remove(target);
        return -1;
    }
    *status = (int)code;
    return 0;
}

int p5r_http_put_file(const p5r_config *config, const char *path,
                      const char *source, int *status, char *err, size_t errlen)
{
    CURL *curl;
    struct curl_slist *header_list = NULL;
    CURLcode result;
    long code = 0;
    FILE *file;
    struct stat info;

    file = fopen(source, "rb");
    if (!file) {
        seterr(err, errlen, "cannot read %s", source);
        return -1;
    }
    if (fstat(fileno(file), &info) != 0) {
        fclose(file);
        seterr(err, errlen, "cannot stat %s", source);
        return -1;
    }

    curl = make_handle(config, path, &header_list, err, errlen);
    if (!curl) {
        fclose(file);
        return -1;
    }
    curl_easy_setopt(curl, CURLOPT_UPLOAD, 1L);
    curl_easy_setopt(curl, CURLOPT_READDATA, file);
    curl_easy_setopt(curl, CURLOPT_INFILESIZE_LARGE, (curl_off_t)info.st_size);

    result = curl_easy_perform(curl);
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
    finish(curl, header_list);
    fclose(file);

    if (result != CURLE_OK) {
        seterr(err, errlen, "%s", curl_easy_strerror(result));
        return -1;
    }
    *status = (int)code;
    return 0;
}

int p5r_http_post(const p5r_config *config, const char *path, const void *body,
                  size_t body_len, int *status, p5r_headers *headers,
                  char *err, size_t errlen)
{
    CURL *curl;
    struct curl_slist *header_list = NULL;
    CURLcode result;
    long code = 0;
    p5r_headers scratch;

    if (!headers) {
        headers = &scratch;
    }
    p5r_headers_clear(headers);

    curl = make_handle(config, path, &header_list, err, errlen);
    if (!curl) {
        return -1;
    }
    curl_easy_setopt(curl, CURLOPT_POST, 1L);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)body_len);
    curl_easy_setopt(curl, CURLOPT_HEADERFUNCTION, read_header);
    curl_easy_setopt(curl, CURLOPT_HEADERDATA, headers);

    result = curl_easy_perform(curl);
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
    finish(curl, header_list);

    if (result != CURLE_OK) {
        seterr(err, errlen, "%s", curl_easy_strerror(result));
        return -1;
    }
    *status = (int)code;
    return 0;
}
