/* SPDX-License-Identifier: GPL-3.0-or-later */
#include <assert.h>
#include <stdio.h>
#include "inventure_nozzle_offsets.h"

struct writer {
    struct nozzle_offsets_record *slot;
    unsigned remaining;
    int tear;
};

static int program(void *data, unsigned position, uint16_t value)
{
    struct writer *w = data;
    uint8_t *p = (uint8_t *)w->slot + position;
    assert(!(position & 1u) && position < sizeof(*w->slot));
    uint16_t old = info_u16(p);
    assert(old == 0xffffu);
    if (!w->remaining) {
        if (w->tear) {
            /* A cut may leave only some of the requested bits programmed. */
            p[0] = value;
        }
        return 0;
    }
    w->remaining--;
    p[0] = value;
    p[1] = value >> 8;
    return 1;
}

int main(void)
{
    struct nozzle_offsets_record journal[4], baseline[4];
    struct nozzle_offsets first = {1, 5, {-10950000, 451562, 1635287}, {0, 0}};
    struct nozzle_offsets second = {2, 11, {-10950000, 451562, 1635287}, {230000, -400000}};
    struct nozzle_offsets read;
    unsigned next;
    assert(nozzle_offsets_valid(&first) && nozzle_offsets_valid(&second));
    memset(journal, 0xff, sizeof(journal));
    assert(nozzle_offsets_scan(journal, 4, &read, &next) && !read.revision && !next);
    struct writer w = {journal, 32, 0};
    assert(nozzle_offsets_append(journal, &first, program, &w));
    unsigned first_words = 32 - w.remaining;
    memcpy(baseline, journal, sizeof(baseline));
    w = (struct writer){journal + 1, 32, 0};
    assert(nozzle_offsets_append(journal + 1, &second, program, &w));
    unsigned second_words = 32 - w.remaining, cases = 0;
    assert(nozzle_offsets_scan(journal, 4, &read, &next) && read.revision == 2 && next == 2);
    assert(!memcmp(&read, &second, sizeof(read)));
    for (unsigned revision = 0; revision < 2; revision++) {
        unsigned writes = revision ? second_words : first_words;
        const struct nozzle_offsets *target = revision ? &second : &first;
        for (unsigned cut = 0; cut < writes; cut++) {
            for (int tear = 0; tear <= 1; tear++) {
                memset(journal, 0xff, sizeof(journal));
                if (revision)
                    memcpy(journal, baseline, sizeof(journal));
                w = (struct writer){journal + revision, cut, tear};
                assert(!nozzle_offsets_append(w.slot, target, program, &w));
                assert(nozzle_offsets_scan(journal, 4, &read, &next));
                assert(read.revision == revision && next >= revision && next <= revision + 1);
                if (revision)
                    assert(!memcmp(journal, baseline, sizeof(*journal)));
                w = (struct writer){journal + next, 32, 0};
                assert(nozzle_offsets_append(w.slot, target, program, &w));
                assert(nozzle_offsets_scan(journal, 4, &read, &next));
                assert(!memcmp(&read, target, sizeof(read)));
                cases++;
            }
        }
    }
    journal[0].crc ^= 1;
    assert(!nozzle_offsets_scan(journal, 4, &read, &next));
    memset(journal, 0xff, sizeof(journal));
    journal[3].crc = 0x1234;
    assert(!nozzle_offsets_scan(journal, 4, &read, &next));
    second.pad[2] = 10000001;
    assert(!nozzle_offsets_valid(&second));
    printf("PASS %u interrupted initial/update writes, CRC and foreign Flash refusal\n", cases);
}
