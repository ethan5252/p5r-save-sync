#include "manifest.h"
#include "sha256.h"

#include <dirent.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define PATH_BUF 512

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

static int valid_sha(const char *sha)
{
    size_t i;
    if (strlen(sha) != 64) {
        return 0;
    }
    for (i = 0; i < 64; i++) {
        char c = sha[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
            return 0;
        }
    }
    return 1;
}

int p5r_path_valid(const char *path)
{
    size_t len, i;
    const char *segment;

    if (!path) {
        return 0;
    }
    len = strlen(path);
    if (len == 0 || len > P5R_MAX_PATH) {
        return 0;
    }
    if (path[0] == '/' || path[len - 1] == '/' || strstr(path, "//")) {
        return 0;
    }
    for (i = 0; i < len; i++) {
        unsigned char c = (unsigned char)path[i];
        if (c < 0x20 || c == 0x7f || c == '\\') {
            return 0;
        }
    }

    segment = path;
    for (;;) {
        const char *slash = strchr(segment, '/');
        size_t seglen = slash ? (size_t)(slash - segment) : strlen(segment);
        if (seglen == 0) {
            return 0;
        }
        if (seglen == 1 && segment[0] == '.') {
            return 0;
        }
        if (seglen == 2 && segment[0] == '.' && segment[1] == '.') {
            return 0;
        }
        if (!slash) {
            break;
        }
        segment = slash + 1;
    }
    return 1;
}

int p5r_path_excluded(const char *name)
{
    size_t len;
    if (!name) {
        return 1;
    }
    len = strlen(name);
    if (strcmp(name, ".DS_Store") == 0 || strcmp(name, "desktop.ini") == 0) {
        return 1;
    }
    if (len >= 4 && strcmp(name + len - 4, ".tmp") == 0) {
        return 1;
    }
    if (len >= 2 && name[0] == '.' && name[1] == '_') {
        return 1;
    }
    return 0;
}

/* ------------------------------------------------------------------ lists */

void p5r_list_init(p5r_entry_list *list)
{
    list->items = NULL;
    list->count = 0;
    list->cap = 0;
}

void p5r_list_free(p5r_entry_list *list)
{
    free(list->items);
    p5r_list_init(list);
}

static int list_reserve(p5r_entry_list *list, size_t want)
{
    size_t cap;
    p5r_entry *items;

    if (want <= list->cap) {
        return 0;
    }
    cap = list->cap ? list->cap * 2 : 32;
    while (cap < want) {
        cap *= 2;
    }
    items = realloc(list->items, cap * sizeof(*items));
    if (!items) {
        return -1;
    }
    list->items = items;
    list->cap = cap;
    return 0;
}

int p5r_list_add(p5r_entry_list *list, const p5r_entry *entry)
{
    if (list->count >= P5R_MAX_FILES) {
        return -1;
    }
    if (list_reserve(list, list->count + 1) != 0) {
        return -1;
    }
    list->items[list->count++] = *entry;
    return 0;
}

static int entry_cmp(const void *a, const void *b)
{
    const p5r_entry *ea = (const p5r_entry *)a;
    const p5r_entry *eb = (const p5r_entry *)b;
    return strcmp(ea->path, eb->path);
}

void p5r_list_sort(p5r_entry_list *list)
{
    if (list->count > 1) {
        qsort(list->items, list->count, sizeof(*list->items), entry_cmp);
    }
}

int p5r_list_find(const p5r_entry_list *list, const char *path)
{
    size_t i;
    for (i = 0; i < list->count; i++) {
        if (strcmp(list->items[i].path, path) == 0) {
            return (int)i;
        }
    }
    return -1;
}

void p5r_manifest_init(p5r_manifest *manifest)
{
    memset(manifest, 0, sizeof(*manifest));
    p5r_list_init(&manifest->files);
}

void p5r_manifest_free(p5r_manifest *manifest)
{
    p5r_list_free(&manifest->files);
    memset(manifest, 0, sizeof(*manifest));
}

/* ------------------------------------------------------------------ hashing */

int p5r_sha256_file(const char *path, char out_hex[65], uint64_t *out_size,
                    char *err, size_t errlen)
{
    FILE *file;
    p5r_sha256_ctx ctx;
    uint8_t buffer[65536];
    uint8_t digest[32];
    size_t got;
    uint64_t total = 0;

    file = fopen(path, "rb");
    if (!file) {
        seterr(err, errlen, "cannot open %s: %s", path, strerror(errno));
        return -1;
    }
    p5r_sha256_init(&ctx);
    while ((got = fread(buffer, 1, sizeof(buffer), file)) > 0) {
        total += got;
        if (total > P5R_MAX_FILE_SIZE) {
            fclose(file);
            seterr(err, errlen, "%s is larger than the save limit", path);
            return -1;
        }
        p5r_sha256_update(&ctx, buffer, got);
    }
    if (ferror(file)) {
        fclose(file);
        seterr(err, errlen, "cannot read %s", path);
        return -1;
    }
    fclose(file);

    p5r_sha256_final(&ctx, digest);
    p5r_sha256_hex(digest, out_hex);
    if (out_size) {
        *out_size = total;
    }
    return 0;
}

/* ------------------------------------------------------------------- scan */

static int scan_rec(const char *root, const char *rel, int depth,
                    p5r_entry_list *out, uint64_t *total, int64_t *newest,
                    char *err, size_t errlen)
{
    char dirpath[PATH_BUF];
    DIR *dir;
    struct dirent *de;

    if (rel[0]) {
        snprintf(dirpath, sizeof(dirpath), "%s/%s", root, rel);
    } else {
        snprintf(dirpath, sizeof(dirpath), "%s", root);
    }

    dir = opendir(dirpath);
    if (!dir) {
        seterr(err, errlen, "cannot open %s: %s", dirpath, strerror(errno));
        return -1;
    }

    while ((de = readdir(dir)) != NULL) {
        char child_rel[P5R_MAX_PATH + 1];
        char child_path[PATH_BUF];
        struct stat st;
        p5r_entry entry;

        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) {
            continue;
        }
        if (p5r_path_excluded(de->d_name)) {
            continue;
        }

        {
            size_t rel_len = strlen(rel);
            size_t name_len = strlen(de->d_name);
            size_t need = rel_len + (rel_len ? 1 : 0) + name_len;
            if (need > P5R_MAX_PATH) {
                closedir(dir);
                seterr(err, errlen, "path too long: %s/%s", rel, de->d_name);
                return -1;
            }
            if (rel_len) {
                memcpy(child_rel, rel, rel_len);
                child_rel[rel_len] = '/';
                memcpy(child_rel + rel_len + 1, de->d_name, name_len + 1);
            } else {
                memcpy(child_rel, de->d_name, name_len + 1);
            }
        }
        snprintf(child_path, sizeof(child_path), "%s/%s", root, child_rel);

        if (stat(child_path, &st) != 0) {
            /* Vanished between readdir and stat; ignore it. */
            continue;
        }

        if (S_ISDIR(st.st_mode)) {
            if (depth >= 8) {
                closedir(dir);
                seterr(err, errlen, "folder nesting is too deep at %s", child_rel);
                return -1;
            }
            if (scan_rec(root, child_rel, depth + 1, out, total, newest,
                         err, errlen) != 0) {
                closedir(dir);
                return -1;
            }
            continue;
        }
        if (!S_ISREG(st.st_mode)) {
            continue;
        }

        *total += (uint64_t)st.st_size;
        if (*total > P5R_MAX_TOTAL_SIZE) {
            closedir(dir);
            seterr(err, errlen, "save folder is larger than the sync limit");
            return -1;
        }

        memset(&entry, 0, sizeof(entry));
        snprintf(entry.path, sizeof(entry.path), "%s", child_rel);
        entry.size = (uint64_t)st.st_size;
        entry.mtime = (int64_t)st.st_mtime;
        if (p5r_sha256_file(child_path, entry.sha, &entry.size, err, errlen) != 0) {
            closedir(dir);
            return -1;
        }
        if (p5r_list_add(out, &entry) != 0) {
            closedir(dir);
            seterr(err, errlen, "too many files (limit %d)", P5R_MAX_FILES);
            return -1;
        }
        if (entry.mtime > *newest) {
            *newest = entry.mtime;
        }
    }

    closedir(dir);
    return 0;
}

int p5r_scan_dir(const char *root, p5r_entry_list *out, int64_t *newest_mtime,
                 char *err, size_t errlen)
{
    uint64_t total = 0;
    int64_t newest = 0;
    int rc;

    p5r_list_init(out);
    rc = scan_rec(root, "", 0, out, &total, &newest, err, errlen);
    if (rc != 0) {
        p5r_list_free(out);
        return -1;
    }
    p5r_list_sort(out);
    if (newest_mtime) {
        *newest_mtime = newest;
    }
    return 0;
}

/* ---------------------------------------------------------------- manifest */

void p5r_manifest_id(const p5r_entry_list *list, char out[65])
{
    p5r_sha256_ctx ctx;
    uint8_t digest[32];
    size_t i;

    p5r_sha256_init(&ctx);
    for (i = 0; i < list->count; i++) {
        char line[P5R_MAX_PATH + 96];
        int len = snprintf(line, sizeof(line), "%s %llu %s\n", list->items[i].sha,
                           (unsigned long long)list->items[i].size,
                           list->items[i].path);
        if (len > 0) {
            p5r_sha256_update(&ctx, line, (size_t)len);
        }
    }
    p5r_sha256_final(&ctx, digest);
    p5r_sha256_hex(digest, out);
}

int p5r_manifest_build(const p5r_entry_list *list, const char *origin,
                       int64_t created, char **out, size_t *out_len,
                       char *err, size_t errlen)
{
    size_t cap, len = 0, i;
    char *buffer;

    if (!origin || strlen(origin) == 0 || strlen(origin) > 15) {
        seterr(err, errlen, "invalid manifest origin");
        return -1;
    }

    cap = 256 + list->count * (P5R_MAX_PATH + 128);
    buffer = malloc(cap);
    if (!buffer) {
        seterr(err, errlen, "out of memory");
        return -1;
    }

    len += (size_t)snprintf(buffer + len, cap - len,
                            "p5rsync 1\ncreated %lld\norigin %s\ncount %zu\n",
                            (long long)created, origin, list->count);

    for (i = 0; i < list->count; i++) {
        const p5r_entry *entry = &list->items[i];
        if (!p5r_path_valid(entry->path) || !valid_sha(entry->sha)) {
            free(buffer);
            seterr(err, errlen, "refusing to send an invalid entry");
            return -1;
        }
        len += (size_t)snprintf(buffer + len, cap - len, "%s %llu %s\n",
                                entry->sha, (unsigned long long)entry->size,
                                entry->path);
        if (len + 1 >= cap) {
            free(buffer);
            seterr(err, errlen, "manifest too large");
            return -1;
        }
    }

    *out = buffer;
    *out_len = len;
    return 0;
}

static int parse_entry(char *line, p5r_manifest *m, char *err, size_t errlen)
{
    char *first = strchr(line, ' ');
    char *second;
    const char *sha, *size_text, *path;
    char *end = NULL;
    unsigned long long size;
    p5r_entry entry;

    if (!first) {
        seterr(err, errlen, "malformed manifest entry");
        return -1;
    }
    second = strchr(first + 1, ' ');
    if (!second) {
        seterr(err, errlen, "malformed manifest entry");
        return -1;
    }
    *first = '\0';
    *second = '\0';
    sha = line;
    size_text = first + 1;
    path = second + 1;

    if (!valid_sha(sha) || !p5r_path_valid(path)) {
        seterr(err, errlen, "manifest entry has an invalid hash or path");
        return -1;
    }
    errno = 0;
    size = strtoull(size_text, &end, 10);
    if (errno != 0 || !end || *end != '\0' || size > P5R_MAX_FILE_SIZE) {
        seterr(err, errlen, "manifest entry has an invalid size");
        return -1;
    }
    if (p5r_list_find(&m->files, path) >= 0) {
        seterr(err, errlen, "manifest has a duplicate path: %s", path);
        return -1;
    }

    memset(&entry, 0, sizeof(entry));
    snprintf(entry.path, sizeof(entry.path), "%s", path);
    snprintf(entry.sha, sizeof(entry.sha), "%s", sha);
    entry.size = (uint64_t)size;
    if (p5r_list_add(&m->files, &entry) != 0) {
        seterr(err, errlen, "too many files in manifest");
        return -1;
    }
    return 0;
}

int p5r_manifest_parse(const char *text, size_t len, p5r_manifest *out,
                       char *err, size_t errlen)
{
    char *buffer;
    char *save = NULL;
    char *line;
    int have_origin = 0;
    long count = -1;
    int rc = -1;

    p5r_manifest_init(out);
    if (len == 0 || len > P5R_MAX_MANIFEST_BYTES) {
        seterr(err, errlen, "manifest has an invalid size");
        return -1;
    }

    buffer = malloc(len + 1);
    if (!buffer) {
        seterr(err, errlen, "out of memory");
        return -1;
    }
    memcpy(buffer, text, len);
    buffer[len] = '\0';

    line = strtok_r(buffer, "\n", &save);
    if (!line || strcmp(line, "p5rsync 1") != 0) {
        seterr(err, errlen, "unsupported manifest format");
        goto done;
    }

    while ((line = strtok_r(NULL, "\n", &save)) != NULL) {
        size_t line_len = strlen(line);
        if (line_len == 0) {
            continue;
        }
        if (strncmp(line, "created ", 8) == 0) {
            out->created = (int64_t)strtoll(line + 8, NULL, 10);
        } else if (strncmp(line, "origin ", 7) == 0) {
            snprintf(out->origin, sizeof(out->origin), "%s", line + 7);
            have_origin = 1;
        } else if (strncmp(line, "count ", 6) == 0) {
            count = strtol(line + 6, NULL, 10);
            if (count < 0 || count > P5R_MAX_FILES) {
                seterr(err, errlen, "manifest count out of range");
                goto done;
            }
        } else if (parse_entry(line, out, err, errlen) != 0) {
            goto done;
        }
    }

    if (!have_origin) {
        seterr(err, errlen, "manifest has no origin");
        goto done;
    }
    if (count >= 0 && (size_t)count != out->files.count) {
        seterr(err, errlen, "manifest count does not match its entries");
        goto done;
    }
    p5r_list_sort(&out->files);
    rc = 0;

done:
    free(buffer);
    if (rc != 0) {
        p5r_manifest_free(out);
    }
    return rc;
}
