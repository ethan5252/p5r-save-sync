#include "sync.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "localsave.h"
#include "manifest.h"
#include "net.h"
#include "util.h"

static void report(p5r_progress_fn progress, void *userdata, const char *fmt, ...)
{
    char line[256];
    va_list ap;

    va_start(ap, fmt);
    vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);
    if (progress) {
        progress(line, userdata);
    }
}

static void set_summary(char *summary, size_t summary_len, const char *fmt, ...)
{
    va_list ap;
    if (!summary || summary_len == 0) {
        return;
    }
    va_start(ap, fmt);
    vsnprintf(summary, summary_len, fmt, ap);
    va_end(ap);
}

static int do_push(p5r_sync_ctx *ctx, const p5r_entry_list *local,
                   const p5r_entry_list *remote, int have_remote,
                   const char *remote_id, const char *local_id,
                   int64_t created, p5r_progress_fn progress,
                   void *progress_ud, char *summary, size_t summary_len)
{
    const char *root = p5r_savefs_root(ctx->save);
    char err[256];
    char path[192];
    char *wire = NULL;
    size_t wire_len = 0;
    p5r_headers headers;
    int uploaded = 0;
    int status = 0;

    for (size_t i = 0; i < local->count; i++) {
        const p5r_entry *entry = &local->items[i];
        const p5r_entry *other = NULL;

        if (have_remote) {
            int index = p5r_list_find(remote, entry->path);
            if (index >= 0) {
                other = &remote->items[index];
            }
        }
        if (other && strcmp(other->sha, entry->sha) == 0) {
            continue;
        }

        char source[512];
        snprintf(source, sizeof(source), "%s/%s", root, entry->path);
        snprintf(path, sizeof(path), "/api/v1/blob/%s", entry->sha);
        report(progress, progress_ud, "Uploading %s", entry->path);
        if (p5r_http_put_file(ctx->config, path, source, &status, err,
                              sizeof(err)) != 0) {
            set_summary(summary, summary_len,
                        "Upload failed (%s):\n%s", entry->path, err);
            return P5R_SYNC_ERROR;
        }
        if (status != 200 && status != 201) {
            set_summary(summary, summary_len,
                        "The PC rejected %s (HTTP %d).", entry->path, status);
            return P5R_SYNC_ERROR;
        }
        uploaded++;
    }

    if (p5r_manifest_build(local, "switch", created, &wire, &wire_len, err,
                           sizeof(err)) != 0) {
        set_summary(summary, summary_len, "Cannot build the save list: %s", err);
        return P5R_SYNC_ERROR;
    }

    snprintf(path, sizeof(path), "/api/v1/manifest?base=%s",
             have_remote ? remote_id : "");
    report(progress, progress_ud, "Sending the new save list ...");
    if (p5r_http_post(ctx->config, path, wire, wire_len, &status, &headers, err,
                      sizeof(err)) != 0) {
        free(wire);
        set_summary(summary, summary_len, "Upload failed: %s", err);
        return P5R_SYNC_ERROR;
    }
    free(wire);

    if (status == 409) {
        set_summary(summary, summary_len,
                    "The PC's save changed while uploading.\nSync again to pick it up.");
        return P5R_SYNC_RETRY;
    }
    if (status != 200) {
        set_summary(summary, summary_len,
                    "The PC could not store the save (HTTP %d).", status);
        return P5R_SYNC_ERROR;
    }

    p5r_state_write(P5R_STATE_PATH, local_id, p5r_now(), err, sizeof(err));
    snprintf(ctx->last_id, sizeof(ctx->last_id), "%s", local_id);

    if (strcmp(headers.apply, "conflict") == 0) {
        set_summary(summary, summary_len,
                    "Uploaded %d file(s).\nThe PC had newer local changes and kept\nthem; resolve on the PC with 'p5r-sync resolve'.",
                    uploaded);
    } else {
        set_summary(summary, summary_len,
                    "Uploaded %d file(s) to the PC.", uploaded);
    }
    report(progress, progress_ud, "Upload complete");
    return P5R_SYNC_OK;
}

static int do_pull(p5r_sync_ctx *ctx, const p5r_manifest *remote,
                   const char *remote_id, const p5r_entry_list *local,
                   p5r_progress_fn progress, void *progress_ud,
                   char *summary, size_t summary_len)
{
    const char *root = p5r_savefs_root(ctx->save);
    char err[256];
    char path[192];
    char backup[512];
    int status = 0;
    int downloaded = 0;

    p5r_mkdir_p(P5R_TMP_DIR);
    p5r_clear_dir(P5R_TMP_DIR);

    for (size_t i = 0; i < remote->files.count; i++) {
        const p5r_entry *entry = &remote->files.items[i];
        char blob[512];
        char have_sha[65];
        uint64_t have_size = 0;
        int index = p5r_list_find(local, entry->path);

        if (index >= 0 &&
            strcmp(local->items[index].sha, entry->sha) == 0) {
            continue;
        }

        snprintf(blob, sizeof(blob), "%s/%s", P5R_TMP_DIR, entry->sha);
        if (p5r_file_exists(blob) &&
            p5r_sha256_file(blob, have_sha, &have_size, err, sizeof(err)) == 0 &&
            strcmp(have_sha, entry->sha) == 0 && have_size == entry->size) {
            continue;
        }

        snprintf(path, sizeof(path), "/api/v1/blob/%s", entry->sha);
        report(progress, progress_ud, "Downloading %s", entry->path);
        if (p5r_http_get_file(ctx->config, path, blob, &status, NULL, err,
                              sizeof(err)) != 0) {
            set_summary(summary, summary_len,
                        "Download failed (%s):\n%s", entry->path, err);
            return P5R_SYNC_ERROR;
        }
        if (status != 200) {
            set_summary(summary, summary_len,
                        "The PC does not have %s (HTTP %d).", entry->path, status);
            return P5R_SYNC_ERROR;
        }
        if (p5r_sha256_file(blob, have_sha, &have_size, err, sizeof(err)) != 0 ||
            strcmp(have_sha, entry->sha) != 0 || have_size != entry->size) {
            remove(blob);
            set_summary(summary, summary_len,
                        "%s arrived corrupted. Nothing was changed.", entry->path);
            return P5R_SYNC_ERROR;
        }
        downloaded++;
    }

    if (local->count > 0) {
        report(progress, progress_ud, "Backing up the current save ...");
        if (p5r_backup_save(root, P5R_BACKUP_DIR, local, "pull", backup,
                            sizeof(backup), err, sizeof(err)) != 0) {
            set_summary(summary, summary_len,
                        "Cannot back up the current save: %s", err);
            return P5R_SYNC_ERROR;
        }
    }

    report(progress, progress_ud, "Writing the save data ...");
    if (p5r_apply_manifest(root, P5R_TMP_DIR, remote, ctx->save->device, err,
                           sizeof(err)) != 0) {
        set_summary(summary, summary_len,
                    "Cannot update the save data: %s\nA backup was kept on the SD card.",
                    err);
        return P5R_SYNC_ERROR;
    }

    p5r_state_write(P5R_STATE_PATH, remote_id, p5r_now(), err, sizeof(err));
    snprintf(ctx->last_id, sizeof(ctx->last_id), "%s", remote_id);
    p5r_clear_dir(P5R_TMP_DIR);

    set_summary(summary, summary_len, "Downloaded %d file(s) to the Switch.",
                downloaded);
    report(progress, progress_ud, "Download complete");
    return P5R_SYNC_OK;
}

int p5r_sync_run(p5r_sync_ctx *ctx, p5r_sync_mode mode,
                 p5r_progress_fn progress, void *progress_ud,
                 char *summary, size_t summary_len)
{
    const char *root = p5r_savefs_root(ctx->save);
    p5r_entry_list local;
    p5r_manifest remote;
    char local_id[65];
    char remote_id[65];
    char err[256];
    char path[192];
    char *body = NULL;
    size_t body_len = 0;
    int status = 0;
    int have_remote = 0;
    int action = 0;
    int rc = P5R_SYNC_ERROR;
    int64_t newest = 0;
    int64_t created;

    if (summary && summary_len) {
        summary[0] = '\0';
    }
    p5r_manifest_init(&remote);
    remote_id[0] = '\0';

    p5r_mkdir_p(P5R_BASE_DIR);
    p5r_mkdir_p(P5R_TMP_DIR);
    p5r_mkdir_p(P5R_BACKUP_DIR);

    if (p5r_scan_dir(root, &local, &newest, err, sizeof(err)) != 0) {
        set_summary(summary, summary_len, "Cannot read the save data:\n%s", err);
        return P5R_SYNC_ERROR;
    }
    if (local.count == 0) {
        set_summary(summary, summary_len,
                    "The save data is empty.\nStart Persona 5 Royal and save once.");
        p5r_list_free(&local);
        return P5R_SYNC_ERROR;
    }
    p5r_manifest_id(&local, local_id);

    report(progress, progress_ud, "Contacting %s:%d ...", ctx->config->server,
           ctx->config->port);
    snprintf(path, sizeof(path), "/api/v1/manifest?have=%s", local_id);
    if (p5r_http_get(ctx->config, path, &body, &body_len, &status, NULL, err,
                     sizeof(err)) != 0) {
        set_summary(summary, summary_len,
                    "Cannot reach the PC at %s:%d.\n%s",
                    ctx->config->server, ctx->config->port, err);
        goto done;
    }

    if (status == 401) {
        set_summary(summary, summary_len,
                    "The PC rejected the pairing token.\nRun 'p5r-sync pair' again and replace\nconfig.ini on the SD card.");
        goto done;
    }
    if (status == 200) {
        if (p5r_manifest_parse(body, body_len, &remote, err, sizeof(err)) != 0) {
            set_summary(summary, summary_len,
                        "The PC sent an unreadable save list:\n%s", err);
            goto done;
        }
        have_remote = 1;
        p5r_manifest_id(&remote.files, remote_id);
    } else if (status == 404) {
        have_remote = 0;
    } else if (status == 204) {
        p5r_state_write(P5R_STATE_PATH, local_id, p5r_now(), err, sizeof(err));
        snprintf(ctx->last_id, sizeof(ctx->last_id), "%s", local_id);
        set_summary(summary, summary_len, "Already in sync.");
        rc = P5R_SYNC_OK;
        goto done;
    } else {
        set_summary(summary, summary_len, "The PC returned HTTP %d.", status);
        goto done;
    }
    free(body);
    body = NULL;

    if (!have_remote) {
        action = 1;
    } else if (strcmp(local_id, remote_id) == 0) {
        p5r_state_write(P5R_STATE_PATH, local_id, p5r_now(), err, sizeof(err));
        snprintf(ctx->last_id, sizeof(ctx->last_id), "%s", local_id);
        set_summary(summary, summary_len, "Already in sync.");
        rc = P5R_SYNC_OK;
        goto done;
    } else if (mode == P5R_SYNC_UPLOAD) {
        action = 1;
    } else if (mode == P5R_SYNC_DOWNLOAD) {
        action = 2;
    } else if (ctx->last_id[0] && strcmp(local_id, ctx->last_id) == 0) {
        /* Only the PC changed: take its save. */
        action = 2;
    } else if (ctx->last_id[0] && strcmp(remote_id, ctx->last_id) == 0) {
        /* Only the Switch changed: send its save. */
        action = 1;
    } else {
        int first_sync = ctx->last_id[0] == '\0';
        int keep = 1;
        if (ctx->conflict) {
            keep = ctx->conflict(ctx->conflict_ud, remote_id, remote.created,
                                 first_sync);
        }
        if (keep < 0) {
            set_summary(summary, summary_len, "Sync cancelled.");
            goto done;
        }
        action = keep == 0 ? 1 : 2;
    }

    created = p5r_now();
    if (created <= 0) {
        created = 1;
    }

    if (action == 1) {
        rc = do_push(ctx, &local, &remote.files, have_remote, remote_id,
                     local_id, created, progress, progress_ud, summary,
                     summary_len);
    } else {
        rc = do_pull(ctx, &remote, remote_id, &local, progress, progress_ud,
                     summary, summary_len);
    }

done:
    free(body);
    p5r_manifest_free(&remote);
    p5r_list_free(&local);
    return rc;
}
