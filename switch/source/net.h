/* Minimal HTTP helpers around libcurl, using only headers for metadata. */
#pragma once

#include <stddef.h>

#include "config.h"

typedef struct {
    char snapshot[65];
    char origin[16];
    char reason[32];
    char apply[32];
    char missing[1024];
    long long created;
} p5r_headers;

void p5r_headers_clear(p5r_headers *headers);

int p5r_http_init(char *err, size_t errlen);
void p5r_http_exit(void);

/* All return 0 when the request completed (check *status) and -1 on transport
 * errors, which are described in err. */
int p5r_http_get(const p5r_config *config, const char *path, char **body,
                 size_t *body_len, int *status, p5r_headers *headers,
                 char *err, size_t errlen);

int p5r_http_get_file(const p5r_config *config, const char *path,
                      const char *target, int *status, p5r_headers *headers,
                      char *err, size_t errlen);

int p5r_http_put_file(const p5r_config *config, const char *path,
                      const char *source, int *status, char *err, size_t errlen);

int p5r_http_post(const p5r_config *config, const char *path, const void *body,
                  size_t body_len, int *status, p5r_headers *headers,
                  char *err, size_t errlen);
