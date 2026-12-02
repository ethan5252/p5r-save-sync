/* Text UI helpers (libnx console + pad). */
#pragma once

#include <stdint.h>

#define UI_ANY 0xFFFFFFFFFFFFFFFFull

void ui_init(void);
void ui_exit(void);
void ui_clear(void);
void ui_printf(const char *fmt, ...);
void ui_update(void);
void ui_log(const char *line);

/* Wait for any of the buttons in mask. seconds < 0 waits forever.
 * Returns the pressed buttons, or 0 on timeout. */
uint64_t ui_wait(uint64_t mask, int seconds);

/* Two-way prompt. Returns 0 = left, 1 = right, -1 = cancelled. */
int ui_choice(const char *title, const char *left, const char *right,
              const char *remote_info, const char *local_info, int default_right);

void ui_error(const char *title, const char *message, const char *hint);
