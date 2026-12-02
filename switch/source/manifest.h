/* Manifest scanning/parsing shared with the PC companion.
 *
 * The wire format is line based ASCII so it can be produced and consumed
 * without a JSON library:
 *
 *   p5rsync 1
 *   created 1764678000
 *   origin switch
 *   count 2
 *   <sha256> <size> DATA01/DATA.DAT
 *   <sha256> <size> SYSTEM/SYSTEM.DAT
 *
 * The snapshot id is the SHA-256 of the entry lines only, sorted by path.
 */
#pragma once

#include <stddef.h>
#include <stdint.h>

#define P5R_MAX_FILES 256
#define P5R_MAX_FILE_SIZE (32ull * 1024ull * 1024ull)
#define P5R_MAX_TOTAL_SIZE (256ull * 1024ull * 1024ull)
#define P5R_MAX_PATH 240
#define P5R_MAX_MANIFEST_BYTES (1024u * 1024u)

typedef struct {
    char path[P5R_MAX_PATH + 1];
    uint64_t size;
    char sha[65];
    int64_t mtime;
} p5r_entry;

typedef struct {
    p5r_entry *items;
    size_t count;
    size_t cap;
} p5r_entry_list;

typedef struct {
    char origin[16];
    int64_t created;
    p5r_entry_list files;
} p5r_manifest;

void p5r_list_init(p5r_entry_list *list);
void p5r_list_free(p5r_entry_list *list);
void p5r_list_sort(p5r_entry_list *list);
int p5r_list_add(p5r_entry_list *list, const p5r_entry *entry);
int p5r_list_find(const p5r_entry_list *list, const char *path);

void p5r_manifest_init(p5r_manifest *manifest);
void p5r_manifest_free(p5r_manifest *manifest);

/* Hash one file, enforcing P5R_MAX_FILE_SIZE. */
int p5r_sha256_file(const char *path, char out_hex[65], uint64_t *out_size,
                    char *err, size_t errlen);

/* Recursively scan a folder; entries are sorted by path. */
int p5r_scan_dir(const char *root, p5r_entry_list *out, int64_t *newest_mtime,
                 char *err, size_t errlen);

void p5r_manifest_id(const p5r_entry_list *list, char out[65]);

int p5r_manifest_build(const p5r_entry_list *list, const char *origin,
                       int64_t created, char **out, size_t *out_len,
                       char *err, size_t errlen);

int p5r_manifest_parse(const char *text, size_t len, p5r_manifest *out,
                       char *err, size_t errlen);

int p5r_path_valid(const char *path);
int p5r_path_excluded(const char *name);
