#include "localsave.h"

#include <dirent.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <switch.h>
#include <sys/stat.h>

#include "util.h"

#define KEEP_BACKUPS 10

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

static void parent_dir(const char *path, char *out, size_t out_len)
{
    char *slash;
    snprintf(out, out_len, "%s", path);
    slash = strrchr(out, '/');
    if (slash) {
        *slash = '\0';
    }
}

int p5r_state_read(const char *path, char *last_id, size_t last_id_len)
{
    FILE *file;
    char line[256];
    int found = 0;

    if (last_id_len) {
        last_id[0] = '\0';
    }
    file = fopen(path, "r");
    if (!file) {
        return 0;
    }
    while (fgets(line, sizeof(line), file)) {
        if (strncmp(line, "last_synced=", 12) == 0) {
            char value[65];
            if (sscanf(line + 12, "%64s", value) == 1) {
                snprintf(last_id, last_id_len, "%s", value);
                found = 1;
            }
        }
    }
    fclose(file);
    return found;
}

int p5r_state_write(const char *path, const char *last_id, int64_t when,
                    char *err, size_t errlen)
{
    char directory[512];
    FILE *file;

    parent_dir(path, directory, sizeof(directory));
    if (p5r_mkdir_p(directory) != 0) {
        seterr(err, errlen, "cannot create %s", directory);
        return -1;
    }
    file = fopen(path, "w");
    if (!file) {
        seterr(err, errlen, "cannot write %s", path);
        return -1;
    }
    fprintf(file, "last_synced=%s\nlast_time=%lld\n", last_id,
            (long long)when);
    if (fclose(file) != 0) {
        seterr(err, errlen, "cannot finish writing %s", path);
        return -1;
    }
    return 0;
}

static void prune_backups(const char *backup_root)
{
    DIR *dir = opendir(backup_root);
    char names[64][32];
    int count = 0;
    struct dirent *entry;

    if (!dir) {
        return;
    }
    while ((entry = readdir(dir)) != NULL && count < 64) {
        char path[512];
        struct stat info;
        if (entry->d_name[0] == '.') {
            continue;
        }
        snprintf(path, sizeof(path), "%s/%s", backup_root, entry->d_name);
        if (stat(path, &info) != 0 || !S_ISDIR(info.st_mode)) {
            continue;
        }
        if (strlen(entry->d_name) >= sizeof(names[0])) {
            continue;
        }
        snprintf(names[count], sizeof(names[0]), "%s", entry->d_name);
        count++;
    }
    closedir(dir);

    for (int i = 1; i < count; i++) {
        char key[32];
        int j;
        snprintf(key, sizeof(key), "%s", names[i]);
        for (j = i - 1; j >= 0 && strcmp(names[j], key) > 0; j--) {
            snprintf(names[j + 1], sizeof(names[j + 1]), "%s", names[j]);
        }
        snprintf(names[j + 1], sizeof(names[j + 1]), "%s", key);
    }
    for (int i = 0; i < count - KEEP_BACKUPS; i++) {
        char path[512];
        if (snprintf(path, sizeof(path), "%s/%s", backup_root, names[i]) >=
            (int)sizeof(path)) {
            continue;
        }
        p5r_remove_tree(path);
    }
}

int p5r_backup_save(const char *root, const char *backup_root,
                    const p5r_entry_list *current, const char *label,
                    char *out_dir, size_t out_dir_len, char *err, size_t errlen)
{
    int64_t stamp = p5r_now();
    int suffix;

    if (stamp <= 0) {
        stamp = 1;
    }
    if (p5r_mkdir_p(backup_root) != 0) {
        seterr(err, errlen, "cannot create %s", backup_root);
        return -1;
    }

    for (suffix = 0; suffix < 100; suffix++) {
        if (suffix == 0) {
            snprintf(out_dir, out_dir_len, "%s/%lld%s%s", backup_root,
                     (long long)stamp, label && label[0] ? "-" : "",
                     label ? label : "");
        } else {
            snprintf(out_dir, out_dir_len, "%s/%lld%s%s-%d", backup_root,
                     (long long)stamp, label && label[0] ? "-" : "",
                     label ? label : "", suffix);
        }
        if (!p5r_is_dir(out_dir)) {
            break;
        }
    }
    if (p5r_mkdir_p(out_dir) != 0) {
        seterr(err, errlen, "cannot create %s", out_dir);
        return -1;
    }

    for (size_t i = 0; i < current->count; i++) {
        char source[512];
        char target[512];
        char directory[512];
        snprintf(source, sizeof(source), "%s/%s", root, current->items[i].path);
        snprintf(target, sizeof(target), "%s/%s", out_dir,
                 current->items[i].path);
        parent_dir(target, directory, sizeof(directory));
        if (p5r_mkdir_p(directory) != 0 ||
            p5r_copy_file(source, target) != 0) {
            seterr(err, errlen, "cannot back up %s", current->items[i].path);
            return -1;
        }
    }

    prune_backups(backup_root);
    return 0;
}

int p5r_apply_manifest(const char *root, const char *blob_dir,
                       const p5r_manifest *manifest, const char *device,
                       char *err, size_t errlen)
{
    p5r_entry_list current;
    Result rc;

    for (size_t i = 0; i < manifest->files.count; i++) {
        const p5r_entry *entry = &manifest->files.items[i];
        char source[512];
        char target[512];
        char directory[512];

        snprintf(target, sizeof(target), "%s/%s", root, entry->path);

        /*
         * do_pull() skips downloading files whose content already matches
         * the console, so an up-to-date local file satisfies this entry
         * without a blob in the download folder.
         */
        if (p5r_file_exists(target)) {
            char have_sha[65];
            uint64_t have_size = 0;
            if (p5r_sha256_file(target, have_sha, &have_size, NULL, 0) == 0 &&
                strcmp(have_sha, entry->sha) == 0 &&
                have_size == entry->size) {
                continue;
            }
        }

        snprintf(source, sizeof(source), "%s/%s", blob_dir, entry->sha);
        if (!p5r_file_exists(source)) {
            seterr(err, errlen, "downloaded file is missing: %s", entry->path);
            return -1;
        }
        parent_dir(target, directory, sizeof(directory));
        if (p5r_mkdir_p(directory) != 0) {
            seterr(err, errlen, "cannot create the folder for %s", entry->path);
            return -1;
        }
        if (p5r_copy_file(source, target) != 0) {
            seterr(err, errlen, "cannot write %s", entry->path);
            return -1;
        }
        rc = fsdevCommitDevice(device);
        if (R_FAILED(rc)) {
            seterr(err, errlen, "cannot commit %s (0x%08x)", entry->path, rc);
            return -1;
        }
    }

    /* Save slots deleted on the other side must disappear here too. */
    if (p5r_scan_dir(root, &current, NULL, err, errlen) != 0) {
        return -1;
    }
    for (size_t i = 0; i < current.count; i++) {
        if (p5r_list_find(&manifest->files, current.items[i].path) < 0) {
            char target[512];
            snprintf(target, sizeof(target), "%s/%s", root,
                     current.items[i].path);
            remove(target);
        }
    }
    p5r_list_free(&current);
    p5r_remove_empty_dirs(root);

    rc = fsdevCommitDevice(device);
    if (R_FAILED(rc)) {
        seterr(err, errlen, "cannot commit the save data (0x%08x)", rc);
        return -1;
    }
    return 0;
}
