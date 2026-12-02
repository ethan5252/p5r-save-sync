/* Host build of the protocol code, so it can be tested without devkitPro.
 *
 *   p5r-hosttest vectors                 SHA-256 known answer tests
 *   p5r-hosttest scan <dir>              print the manifest wire format
 *   p5r-hosttest parse <file>            parse a manifest, print id and count
 *   p5r-hosttest id <dir>                print the snapshot id of a folder
 */
#include "manifest.h"
#include "sha256.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int sha_hex_of(const void *data, size_t len, char out[65])
{
    p5r_sha256_ctx ctx;
    uint8_t digest[32];
    p5r_sha256_init(&ctx);
    p5r_sha256_update(&ctx, data, len);
    p5r_sha256_final(&ctx, digest);
    p5r_sha256_hex(digest, out);
    return 0;
}

static int run_vectors(void)
{
    static const struct {
        const char *input;
        const char *expected;
    } cases[] = {
        {"", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"},
        {"abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"},
        {"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
         "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"},
        {"The quick brown fox jumps over the lazy dog",
         "d7a8fbb307d7809469ca9abcb0082e4f8d5651e46d3cdb762d02d0bf37c9e592"},
    };
    size_t i;
    int failures = 0;

    for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        char hex[65];
        sha_hex_of(cases[i].input, strlen(cases[i].input), hex);
        if (strcmp(hex, cases[i].expected) != 0) {
            fprintf(stderr, "FAIL sha256(%s)\n  got %s\n  want %s\n",
                    cases[i].input, hex, cases[i].expected);
            failures++;
        }
    }

    /* One million 'a' characters. */
    {
        p5r_sha256_ctx ctx;
        uint8_t digest[32];
        char hex[65];
        char chunk[1000];
        int i2;
        memset(chunk, 'a', sizeof(chunk));
        p5r_sha256_init(&ctx);
        for (i2 = 0; i2 < 1000; i2++) {
            p5r_sha256_update(&ctx, chunk, sizeof(chunk));
        }
        p5r_sha256_final(&ctx, digest);
        p5r_sha256_hex(digest, hex);
        if (strcmp(hex,
                   "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0") != 0) {
            fprintf(stderr, "FAIL sha256(1e6 a)\n");
            failures++;
        }
    }

    printf(failures ? "vectors: %d failure(s)\n" : "vectors: ok\n", failures);
    return failures ? 1 : 0;
}

static int run_scan(const char *dir)
{
    p5r_entry_list list;
    char err[256];
    char *wire = NULL;
    size_t wire_len = 0;
    int64_t newest = 0;
    char id[65];

    if (p5r_scan_dir(dir, &list, &newest, err, sizeof(err)) != 0) {
        fprintf(stderr, "scan failed: %s\n", err);
        return 1;
    }
    if (p5r_manifest_build(&list, "test", newest, &wire, &wire_len, err,
                           sizeof(err)) != 0) {
        fprintf(stderr, "build failed: %s\n", err);
        p5r_list_free(&list);
        return 1;
    }
    fwrite(wire, 1, wire_len, stdout);
    p5r_manifest_id(&list, id);
    fprintf(stderr, "id: %s\n", id);
    free(wire);
    p5r_list_free(&list);
    return 0;
}

static int run_id(const char *dir)
{
    p5r_entry_list list;
    char err[256];
    int64_t newest = 0;
    char id[65];

    if (p5r_scan_dir(dir, &list, &newest, err, sizeof(err)) != 0) {
        fprintf(stderr, "scan failed: %s\n", err);
        return 1;
    }
    p5r_manifest_id(&list, id);
    printf("%s\n", id);
    p5r_list_free(&list);
    return 0;
}

static int run_parse(const char *file)
{
    FILE *fh = fopen(file, "rb");
    char *data;
    long size;
    p5r_manifest manifest;
    char err[256];
    char id[65];

    if (!fh) {
        perror("open");
        return 1;
    }
    fseek(fh, 0, SEEK_END);
    size = ftell(fh);
    fseek(fh, 0, SEEK_SET);
    if (size <= 0) {
        fprintf(stderr, "empty manifest\n");
        fclose(fh);
        return 1;
    }
    data = malloc((size_t)size);
    if (!data || fread(data, 1, (size_t)size, fh) != (size_t)size) {
        fprintf(stderr, "read failed\n");
        free(data);
        fclose(fh);
        return 1;
    }
    fclose(fh);

    if (p5r_manifest_parse(data, (size_t)size, &manifest, err, sizeof(err)) != 0) {
        fprintf(stderr, "parse failed: %s\n", err);
        free(data);
        return 1;
    }
    p5r_manifest_id(&manifest.files, id);
    printf("id %s\norigin %s\ncreated %lld\ncount %zu\n", id, manifest.origin,
           (long long)manifest.created, manifest.files.count);
    {
        size_t i;
        for (i = 0; i < manifest.files.count; i++) {
            printf("%s %llu %s\n", manifest.files.items[i].sha,
                   (unsigned long long)manifest.files.items[i].size,
                   manifest.files.items[i].path);
        }
    }
    p5r_manifest_free(&manifest);
    free(data);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr, "usage: %s vectors|scan <dir>|id <dir>|parse <file>\n", argv[0]);
        return 2;
    }
    if (strcmp(argv[1], "vectors") == 0) {
        return run_vectors();
    }
    if (strcmp(argv[1], "scan") == 0 && argc >= 3) {
        return run_scan(argv[2]);
    }
    if (strcmp(argv[1], "id") == 0 && argc >= 3) {
        return run_id(argv[2]);
    }
    if (strcmp(argv[1], "parse") == 0 && argc >= 3) {
        return run_parse(argv[2]);
    }
    fprintf(stderr, "bad arguments\n");
    return 2;
}
