/* Host build of the client's network + manifest code, used to exercise the
 * real daemon end to end without a Switch.
 *
 *   ./netcheck <server> <port> <token> <folder> push|pull
 *
 * "push" uploads the folder as a snapshot; "pull" downloads the PC's latest
 * snapshot into the folder (verifying every hash on the way).
 */
#include "config.h"
#include "manifest.h"
#include "net.h"
#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static void fail(const char *message)
{
    fprintf(stderr, "netcheck: %s\n", message);
    exit(1);
}

static void fail_http(const char *what, const char *err)
{
    fprintf(stderr, "netcheck: %s: %s\n", what, err);
    exit(1);
}

static void mkdir_parents(const char *path)
{
    char buffer[512];
    snprintf(buffer, sizeof(buffer), "%s", path);
    for (char *p = buffer + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            mkdir(buffer, 0777);
            *p = '/';
        }
    }
}

static int copy_file(const char *from, const char *to)
{
    FILE *in = fopen(from, "rb");
    FILE *out;
    char buffer[65536];
    size_t got;
    int ok = 1;

    if (!in) {
        return -1;
    }
    mkdir_parents(to);
    out = fopen(to, "wb");
    if (!out) {
        fclose(in);
        return -1;
    }
    while ((got = fread(buffer, 1, sizeof(buffer), in)) > 0) {
        if (fwrite(buffer, 1, got, out) != got) {
            ok = 0;
            break;
        }
    }
    if (ferror(in)) {
        ok = 0;
    }
    fclose(in);
    if (fclose(out) != 0) {
        ok = 0;
    }
    return ok ? 0 : -1;
}

int main(int argc, char **argv)
{
    p5r_config config;
    p5r_entry_list local;
    p5r_manifest remote;
    char err[256];
    char local_id[65];
    char remote_id[65] = "";
    char path[192];
    char *body = NULL;
    size_t body_len = 0;
    int status = 0;
    int have_remote = 0;
    int64_t newest = 0;
    p5r_headers headers;

    if (argc != 6) {
        fprintf(stderr, "usage: %s <server> <port> <token> <folder> push|pull\n",
                argv[0]);
        return 2;
    }

    memset(&config, 0, sizeof(config));
    snprintf(config.server, sizeof(config.server), "%s", argv[1]);
    config.port = atoi(argv[2]);
    snprintf(config.token, sizeof(config.token), "%s", argv[3]);
    config.auto_sync = 1;

    if (p5r_http_init(err, sizeof(err)) != 0) {
        fail_http("curl init", err);
    }
    if (p5r_scan_dir(argv[4], &local, &newest, err, sizeof(err)) != 0) {
        fail_http("scan", err);
    }
    p5r_manifest_id(&local, local_id);

    snprintf(path, sizeof(path), "/api/v1/manifest?have=%s", local_id);
    if (p5r_http_get(&config, path, &body, &body_len, &status, &headers, err,
                     sizeof(err)) != 0) {
        fail_http("GET manifest", err);
    }

    p5r_manifest_init(&remote);
    if (status == 200) {
        if (p5r_manifest_parse(body, body_len, &remote, err, sizeof(err)) != 0) {
            fail_http("parse manifest", err);
        }
        p5r_manifest_id(&remote.files, remote_id);
        have_remote = 1;
        printf("remote %s (%zu files)\n", remote_id, remote.files.count);
    } else if (status == 204) {
        printf("in-sync %s\n", local_id);
        free(body);
        p5r_list_free(&local);
        return 0;
    } else if (status == 404) {
        printf("remote empty\n");
    } else {
        fprintf(stderr, "netcheck: GET manifest returned HTTP %d\n", status);
        return 1;
    }
    free(body);

    if (strcmp(argv[5], "push") == 0) {
        int uploaded = 0;
        char *wire = NULL;
        size_t wire_len = 0;

        for (size_t i = 0; i < local.count; i++) {
            const p5r_entry *entry = &local.items[i];
            const p5r_entry *other = NULL;
            if (have_remote) {
                int index = p5r_list_find(&remote.files, entry->path);
                if (index >= 0) {
                    other = &remote.files.items[index];
                }
            }
            if (other && strcmp(other->sha, entry->sha) == 0) {
                continue;
            }
            char source[512];
            snprintf(source, sizeof(source), "%s/%s", argv[4], entry->path);
            snprintf(path, sizeof(path), "/api/v1/blob/%s", entry->sha);
            if (p5r_http_put_file(&config, path, source, &status, err,
                                  sizeof(err)) != 0) {
                fail_http("PUT blob", err);
            }
            if (status != 200 && status != 201) {
                fprintf(stderr, "netcheck: PUT blob returned HTTP %d\n", status);
                return 1;
            }
            uploaded++;
        }

        if (p5r_manifest_build(&local, "switch", p5r_now(), &wire, &wire_len,
                               err, sizeof(err)) != 0) {
            fail_http("build manifest", err);
        }
        snprintf(path, sizeof(path), "/api/v1/manifest?base=%s",
                 have_remote ? remote_id : "");
        if (p5r_http_post(&config, path, wire, wire_len, &status, &headers, err,
                          sizeof(err)) != 0) {
            fail_http("POST manifest", err);
        }
        free(wire);
        printf("push http=%d uploaded=%d snapshot=%s apply=%s\n", status,
               uploaded, headers.snapshot, headers.apply);
        return status == 200 ? 0 : 1;
    }

    if (strcmp(argv[5], "pull") == 0) {
        char downloads[512];
        int fetched = 0;
        snprintf(downloads, sizeof(downloads), "%s/../netcheck-dl", argv[4]);
        mkdir(downloads, 0777);

        for (size_t i = 0; i < remote.files.count; i++) {
            const p5r_entry *entry = &remote.files.items[i];
            char blob[1024];
            char have_sha[65];
            uint64_t have_size = 0;
            char target[512];

            if (snprintf(blob, sizeof(blob), "%s/%s", downloads, entry->sha) >=
                (int)sizeof(blob)) {
                fail("download path is too long");
            }
            if (!p5r_file_exists(blob)) {
                snprintf(path, sizeof(path), "/api/v1/blob/%s", entry->sha);
                if (p5r_http_get_file(&config, path, blob, &status, NULL, err,
                                      sizeof(err)) != 0) {
                    fail_http("GET blob", err);
                }
                if (status != 200) {
                    fprintf(stderr, "netcheck: GET blob returned HTTP %d\n",
                            status);
                    return 1;
                }
            }
            if (p5r_sha256_file(blob, have_sha, &have_size, err, sizeof(err)) !=
                    0 ||
                strcmp(have_sha, entry->sha) != 0 || have_size != entry->size) {
                fail("downloaded blob failed verification");
            }
            snprintf(target, sizeof(target), "%s/%s", argv[4], entry->path);
            if (copy_file(blob, target) != 0) {
                fail("cannot write the downloaded file");
            }
            fetched++;
        }
        printf("pull http=%d files=%d\n", status, fetched);
        return 0;
    }

    fprintf(stderr, "netcheck: mode must be push or pull\n");
    return 2;
}
