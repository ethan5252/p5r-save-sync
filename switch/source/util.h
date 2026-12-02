/* Small filesystem/time helpers used by the Switch client. */
#pragma once

#include <stddef.h>
#include <stdint.h>

/* POSIX seconds, or 0 when the console clock is unavailable. */
int64_t p5r_now(void);

/* "YYYY-MM-DD HH:MM" into out (at least 32 bytes). */
void p5r_format_time(int64_t timestamp, char out[32]);

int p5r_mkdir_p(const char *path);
int p5r_copy_file(const char *source, const char *target);
int p5r_file_exists(const char *path);
int p5r_is_dir(const char *path);
int p5r_remove_tree(const char *path);
int p5r_clear_dir(const char *path);
void p5r_remove_empty_dirs(const char *root);
