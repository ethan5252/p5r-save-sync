# Builds the platform-independent protocol code with the host compiler.
CC ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -std=c11 -D_GNU_SOURCE

SOURCES := ../source/manifest.c ../source/sha256.c
HEADERS := ../source/manifest.h ../source/sha256.h

p5r-hosttest: $(SOURCES) $(HEADERS) test_main.c
	$(CC) $(CFLAGS) -I../source -o $@ $(SOURCES) test_main.c

netcheck: netcheck.c ../source/net.c ../source/manifest.c ../source/sha256.c \
          util_host.c ../source/net.h ../source/manifest.h ../source/config.h
	$(CC) $(CFLAGS) -I../source -o $@ netcheck.c ../source/net.c \
		../source/manifest.c ../source/sha256.c util_host.c -lcurl

check: p5r-hosttest netcheck
	./p5r-hosttest vectors
	python3 crosscheck.py

clean:
	rm -f p5r-hosttest netcheck

.PHONY: check clean
