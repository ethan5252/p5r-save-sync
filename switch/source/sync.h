/* The sync engine: compare with the PC and move files in one direction. */
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "config.h"
#include "savefs.h"

typedef enum {
    P5R_SYNC_AUTO = 0,
    P5R_SYNC_UPLOAD,
    P5R_SYNC_DOWNLOAD,
} p5r_sync_mode;

typedef void (*p5r_progress_fn)(const char *line, void *userdata);

/* Return 0 to keep this Switch's save (upload), 1 to keep the PC's save
 * (download) and -1 to cancel. */
typedef int (*p5r_conflict_fn)(void *userdata, const char *remote_id,
                               int64_t remote_created, int first_sync);

typedef struct {
    const p5r_config *config;
    p5r_savefs *save;
    char last_id[65];
    p5r_conflict_fn conflict;
    void *conflict_ud;
} p5r_sync_ctx;

#define P5R_SYNC_OK 0
#define P5R_SYNC_ERROR -1
#define P5R_SYNC_RETRY 1

int p5r_sync_run(p5r_sync_ctx *ctx, p5r_sync_mode mode,
                 p5r_progress_fn progress, void *progress_ud,
                 char *summary, size_t summary_len);
