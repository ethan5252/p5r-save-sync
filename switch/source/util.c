#include "util.h"

#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <switch.h>
#include <unistd.h>

int64_t p5r_now(void)
{
    u64 timestamp = 0;
    if (R_SUCCEEDED(timeGetCurrentTime(TimeType_UserSystemClock, &timestamp)) &&
        timestamp > 100000000ull) {
        return (int64_t)timestamp;
    }
    return 0;
}

void p5r_format_time(int64_t timestamp, char out[32])
{
    TimeCalendarTime calendar;
    TimeCalendarAdditionalInfo info;

    if (timestamp <= 0 ||
        R_FAILED(timeToCalendarTimeWithMyRule((u64)timestamp, &calendar, &info))) {
        snprintf(out, 32, "unknown");
        return;
    }
    snprintf(out, 32, "%04u-%02u-%02u %02u:%02u",
             (unsigned)calendar.year % 10000u, (unsigned)calendar.month % 100u,
             (unsigned)calendar.day % 100u, (unsigned)calendar.hour % 100u,
             (unsigned)calendar.minute % 100u);
}

int p5r_is_dir(const char *path)
{
    struct stat st;
    return stat(path, &st) == 0 && S_ISDIR(st.st_mode);
}

int p5r_file_exists(const char *path)
{
    struct stat st;
    return stat(path, &st) == 0 && S_ISREG(st.st_mode);
}

int p5r_mkdir_p(const char *path)
{
    char buffer[512];
    char *cursor;

    if (snprintf(buffer, sizeof(buffer), "%s", path) >= (int)sizeof(buffer)) {
        return -1;
    }

    cursor = strchr(buffer, ':');
    cursor = cursor ? cursor + 1 : buffer;
    if (*cursor != '/') {
        cursor = buffer;
    }

    for (char *p = cursor; *p; p++) {
        if (*p != '/') {
            continue;
        }
        *p = '\0';
        if (p > cursor && strlen(buffer) > 0) {
            if (mkdir(buffer, 0777) != 0 && errno != EEXIST) {
                *p = '/';
                return -1;
            }
        }
        *p = '/';
    }
    if (mkdir(buffer, 0777) != 0 && errno != EEXIST) {
        return -1;
    }
    return 0;
}

int p5r_copy_file(const char *source, const char *target)
{
    FILE *in;
    FILE *out;
    char buffer[65536];
    size_t got;
    int ok = 1;

    in = fopen(source, "rb");
    if (!in) {
        return -1;
    }
    out = fopen(target, "wb");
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
    if (fclose(out) != 0) {
        ok = 0;
    }
    fclose(in);
    if (!ok) {
        remove(target);
        return -1;
    }
    return 0;
}

int p5r_remove_tree(const char *path)
{
    struct stat st;
    DIR *dir;
    struct dirent *entry;

    if (lstat(path, &st) != 0) {
        return errno == ENOENT ? 0 : -1;
    }
    if (!S_ISDIR(st.st_mode)) {
        return remove(path) == 0 ? 0 : -1;
    }
    dir = opendir(path);
    if (!dir) {
        return -1;
    }
    while ((entry = readdir(dir)) != NULL) {
        char child[512];
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        snprintf(child, sizeof(child), "%s/%s", path, entry->d_name);
        if (p5r_remove_tree(child) != 0) {
            closedir(dir);
            return -1;
        }
    }
    closedir(dir);
    return rmdir(path) == 0 ? 0 : -1;
}

int p5r_clear_dir(const char *path)
{
    DIR *dir = opendir(path);
    struct dirent *entry;

    if (!dir) {
        return 0;
    }
    while ((entry = readdir(dir)) != NULL) {
        char child[512];
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        snprintf(child, sizeof(child), "%s/%s", path, entry->d_name);
        p5r_remove_tree(child);
    }
    closedir(dir);
    return 0;
}

void p5r_remove_empty_dirs(const char *root)
{
    DIR *dir = opendir(root);
    struct dirent *entry;

    if (!dir) {
        return;
    }
    while ((entry = readdir(dir)) != NULL) {
        char child[512];
        struct stat st;
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        snprintf(child, sizeof(child), "%s/%s", root, entry->d_name);
        if (stat(child, &st) == 0 && S_ISDIR(st.st_mode)) {
            p5r_remove_empty_dirs(child);
            rmdir(child);
        }
    }
    closedir(dir);
}
