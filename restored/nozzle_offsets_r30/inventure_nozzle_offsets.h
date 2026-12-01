/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef INVENTURE_NOZZLE_OFFSETS_H
#define INVENTURE_NOZZLE_OFFSETS_H

#include <stddef.h>
#include "inventure_factory_info.h"

#define NOZZLE_OFFSETS_BASE 0x080e0000u
#define NOZZLE_OFFSETS_SLOTS 2048u
#define NOZZLE_OFFSETS_MAGIC 0xc11bu
#define NOZZLE_OFFSETS_COMMITTED 0xa55au
#define NOZZLE_OFFSETS_PAD 1u
#define NOZZLE_OFFSETS_OEM 2u

/* XYZ is the carriage shift in nm for PAD. OEM stores the two r0323
 * residuals, before conversion from nozzle position to carriage shift. */
struct nozzle_offsets {
    uint32_t revision, flags;
    int32_t pad[3], oem[2];
};

struct nozzle_offsets_record {
    uint16_t magic, version;
    struct nozzle_offsets offsets;
    uint32_t crc;
    uint16_t committed, reserved;
};

_Static_assert(sizeof(struct nozzle_offsets_record) == 40, "nozzle offset journal layout");
_Static_assert(NOZZLE_OFFSETS_BASE + NOZZLE_OFFSETS_SLOTS * sizeof(struct nozzle_offsets_record)
               <= 0x08100000u, "nozzle offset journal fits sector 11");

static int
nozzle_offsets_valid(const struct nozzle_offsets *s)
{
    unsigned valid = s->flags & 3u;
    unsigned source = s->flags >> 2;
    if ((source != NOZZLE_OFFSETS_PAD && source != NOZZLE_OFFSETS_OEM) || !(source & valid))
        return 0;
    if (valid & NOZZLE_OFFSETS_PAD) {
        if (s->pad[0] < -15800000 || s->pad[0] > -5800000
            || s->pad[1] < -5000000 || s->pad[1] > 5000000
            || s->pad[2] < -10000000 || s->pad[2] > 10000000)
            return 0;
    } else if (s->pad[0] || s->pad[1] || s->pad[2]) {
        return 0;
    }
    if (valid & NOZZLE_OFFSETS_OEM)
        return s->oem[0] >= -5000000 && s->oem[0] <= 5000000
            && s->oem[1] >= -5000000 && s->oem[1] <= 5000000;
    return !s->oem[0] && !s->oem[1];
}

static uint32_t
nozzle_offsets_crc(const struct nozzle_offsets_record *r)
{
    const uint8_t *bytes = (const uint8_t *)r;
    uint32_t crc = 0xffffffffu;
    for (unsigned i = 0; i < offsetof(struct nozzle_offsets_record, crc); i++)
        crc = info_crc_byte(crc, bytes[i]);
    return crc ^ 0xffffffffu;
}

static int
nozzle_offsets_erased(const void *start, size_t length)
{
    const uint8_t *bytes = start;
    for (unsigned i = 0; i < length; i++)
        if (bytes[i] != 0xff)
            return 0;
    return 1;
}

static int
nozzle_offsets_scan(const struct nozzle_offsets_record *journal, unsigned slots,
                    struct nozzle_offsets *latest, unsigned *next)
{
    memset(latest, 0, sizeof(*latest));
    *next = slots;
    for (unsigned i = 0; i < slots; i++) {
        const struct nozzle_offsets_record *r = journal + i;
        if (nozzle_offsets_erased(r, sizeof(*r))) {
            if (*next == slots)
                *next = i;
            continue;
        }
        if (*next != slots || r->reserved != 0xffffu)
            return 0;
        if (r->magic != NOZZLE_OFFSETS_MAGIC) {
            /* An interrupted first halfword can leave a subset of its
             * programmed bits. No other word has been touched yet. */
            if ((r->magic & NOZZLE_OFFSETS_MAGIC) != NOZZLE_OFFSETS_MAGIC
                || !nozzle_offsets_erased((const uint8_t *)r + 2, sizeof(*r) - 2))
                return 0;
            continue;
        }
        if (r->committed != NOZZLE_OFFSETS_COMMITTED)
            continue;
        if (r->version != 1 || r->crc != nozzle_offsets_crc(r)
            || r->offsets.revision != latest->revision + 1u || !nozzle_offsets_valid(&r->offsets))
            return 0;
        *latest = r->offsets;
    }
    return 1;
}

static int
nozzle_offsets_append(const struct nozzle_offsets_record *slot, const struct nozzle_offsets *value,
                      int (*program)(void *, unsigned, uint16_t), void *context)
{
    if (!nozzle_offsets_erased(slot, sizeof(*slot)))
        return 0;
    struct nozzle_offsets_record record = {
        NOZZLE_OFFSETS_MAGIC, 1, *value, 0, NOZZLE_OFFSETS_COMMITTED, 0xffffu
    };
    record.crc = nozzle_offsets_crc(&record);
    unsigned marker = offsetof(struct nozzle_offsets_record, committed);
    const uint8_t *bytes = (const uint8_t *)&record;
    for (unsigned i = 0; i < marker; i += 2) {
        uint16_t word = info_u16(bytes + i);
        if (word != 0xffffu && !program(context, i, word))
            return 0;
    }
    if (memcmp(slot, &record, marker) || !program(context, marker, record.committed))
        return 0;
    return !memcmp(slot, &record, sizeof(record));
}

#endif
