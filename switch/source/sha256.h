/* Small SHA-256 implementation (FIPS 180-4), no external dependencies. */
#pragma once

#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t data[64];
    size_t datalen;
} p5r_sha256_ctx;

void p5r_sha256_init(p5r_sha256_ctx *ctx);
void p5r_sha256_update(p5r_sha256_ctx *ctx, const void *data, size_t len);
void p5r_sha256_final(p5r_sha256_ctx *ctx, uint8_t out[32]);
void p5r_sha256_hex(const uint8_t digest[32], char out[65]);
