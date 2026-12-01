/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef INVENTURE_NOZZLE_OFFSETS_BANK_H
#define INVENTURE_NOZZLE_OFFSETS_BANK_H

#include "inventure_nozzle_offsets.h"

/* r0323 reserves two bytes per ID in this range. Its compactor and the
 * factory counter both preserve these records. Claim them only if empty
 * or already a complete, CRC-checked nozzle record in our own format. */
enum {
    OFFSET_BANK_FIRST = 23, OFFSET_BANK_WORDS = 17,
    OFFSET_BANK_VERSION = 0xc12bu, OFFSET_BANK_MAX_REVISION = 2048,
    OFFSET_STORAGE_RECOVERY = 5, OFFSET_STORAGE_LAYOUT = 9, OFFSET_STORAGE_RECORDS = 10,
};
_Static_assert(OFFSET_BANK_FIRST + OFFSET_BANK_WORDS <= 50, "reserved OEM record range");

static int
offset_bank_active(const struct info_bank *b)
{
    return b->valid && b->state == 0x8888 && b->has[0]
        && info_u32(b->value[0]) != 0xffffffffu;
}

static uint32_t
offset_bank_crc(const struct info_bank *b)
{
    uint32_t crc = 0xffffffffu;
    for (unsigned id = 0; id < INFO_SLOTS; id++) {
        if (!b->has[id] || (id >= OFFSET_BANK_FIRST && id < OFFSET_BANK_FIRST + OFFSET_BANK_WORDS))
            continue;
        crc = info_crc_byte(crc, id);
        for (unsigned i = 0; i < info_lengths[id]; i++)
            crc = info_crc_byte(crc, b->value[id][i]);
    }
    return crc ^ 0xffffffffu;
}

static uint32_t
offset_words_crc(const uint16_t *words, unsigned n)
{
    uint32_t crc = 0xffffffffu;
    for (unsigned i = 0; i < n; i++) {
        crc = info_crc_byte(crc, words[i]);
        crc = info_crc_byte(crc, words[i] >> 8);
    }
    return crc ^ 0xffffffffu;
}

static uint32_t
offset_words_u32(const uint16_t *words)
{
    return words[0] | (uint32_t)words[1] << 16;
}

static int
offset_bank_decode(const struct info_bank *bank, struct nozzle_offsets *s, uint32_t *base_crc)
{
    unsigned present = 0;
    uint16_t data[OFFSET_BANK_WORDS];
    memset(s, 0, sizeof(*s));
    *base_crc = 0;
    for (unsigned i = 0; i < OFFSET_BANK_WORDS; i++) {
        present += bank->has[OFFSET_BANK_FIRST + i];
        data[i] = info_u16(bank->value[OFFSET_BANK_FIRST + i]);
    }
    if (!present)
        return 1;
    if (present != OFFSET_BANK_WORDS || data[0] != OFFSET_BANK_VERSION
        || !data[1] || data[1] > OFFSET_BANK_MAX_REVISION
        || offset_words_u32(data + 15) != offset_words_crc(data, 15))
        return 0;
    struct nozzle_offsets value = {data[1], data[2],
        {(int32_t)offset_words_u32(data + 3), (int32_t)offset_words_u32(data + 5),
         (int32_t)offset_words_u32(data + 7)},
        {(int32_t)offset_words_u32(data + 9), (int32_t)offset_words_u32(data + 11)}};
    if (!nozzle_offsets_valid(&value))
        return 0;
    *s = value;
    *base_crc = offset_words_u32(data + 13);
    return 1;
}

static void
offset_bank_encode(struct info_bank *bank, const struct nozzle_offsets *s)
{
    uint16_t data[OFFSET_BANK_WORDS] = {OFFSET_BANK_VERSION, s->revision, s->flags};
    uint32_t values[] = {s->pad[0], s->pad[1], s->pad[2], s->oem[0], s->oem[1], offset_bank_crc(bank)};
    for (unsigned i = 0; i < sizeof(values) / sizeof(values[0]); i++) {
        data[3 + 2*i] = values[i];
        data[4 + 2*i] = values[i] >> 16;
    }
    uint32_t crc = offset_words_crc(data, 15);
    data[15] = crc;
    data[16] = crc >> 16;
    for (unsigned i = 0; i < OFFSET_BANK_WORDS; i++) {
        unsigned id = OFFSET_BANK_FIRST + i;
        bank->has[id] = 1;
        bank->value[id][0] = data[i];
        bank->value[id][1] = data[i] >> 8;
    }
}

static int
offset_bank_other_settings_equal(const struct info_bank *a, const struct info_bank *b)
{
    for (unsigned id = 0; id < INFO_SLOTS; id++) {
        if (id >= OFFSET_BANK_FIRST && id < OFFSET_BANK_FIRST + OFFSET_BANK_WORDS)
            continue;
        if (a->has[id] != b->has[id]
            || (a->has[id] && memcmp(a->value[id], b->value[id], info_lengths[id])))
            return 0;
    }
    return 1;
}

struct offset_banks {
    struct info_bank banks[2];
    struct nozzle_offsets latest;
    uint32_t base_crc;
    unsigned source;
};

static unsigned
offset_read_banks(const struct info_io *io, struct offset_banks *state)
{
    struct info_bank *b = state->banks;
    memset(&state->latest, 0, sizeof(state->latest));
    for (unsigned i = 0; i < 2; i++)
        info_decode(io->bank[i], b + i);
    int norm = info_normalized(b);
    if (norm >= 0) {
        state->source = norm;
        return offset_bank_decode(b + norm, &state->latest, &state->base_crc) ? 0 : OFFSET_STORAGE_RECORDS;
    }
    int a = offset_bank_active(b), other = offset_bank_active(b + 1);
    if (!a && !other)
        return OFFSET_STORAGE_LAYOUT;
    unsigned source = a ? 0 : 1;
    if (a && other) {
        struct nozzle_offsets versions[2];
        uint32_t proofs[2];
        for (unsigned i = 0; i < 2; i++)
            if (!offset_bank_decode(b + i, versions + i, proofs + i))
                return OFFSET_STORAGE_LAYOUT;
        source = versions[1].revision > versions[0].revision;
        if (versions[source].revision != versions[1-source].revision + 1u
            || proofs[source] != offset_bank_crc(b + source) || !offset_bank_other_settings_equal(b, b + 1))
            return OFFSET_STORAGE_LAYOUT;
    }
    state->source = source;
    return offset_bank_decode(b + source, &state->latest, &state->base_crc)
        ? OFFSET_STORAGE_RECOVERY : OFFSET_STORAGE_LAYOUT;
}

static int
offset_program_bank(struct info_io *io, unsigned dest, const struct info_bank *data)
{
    if (!io->erase(io->context, dest) || !io->program(io->context, dest, 0, 0xcccc))
        return 0;
    unsigned p = 4;
    for (unsigned id = 0; id < INFO_SLOTS; id++) {
        if (!data->has[id])
            continue;
        if (!io->program(io->context, dest, p, id)
            || !io->program(io->context, dest, p + 2, info_lengths[id]))
            return 0;
        p += 4;
        for (unsigned i = 0; i < info_lengths[id]; i += 2, p += 2) {
            uint16_t word = info_u16(data->value[id] + i);
            if (word != 0xffffu && !io->program(io->context, dest, p, word))
                return 0;
        }
    }
    struct info_bank actual;
    info_decode(io->bank[dest], &actual);
    return actual.valid && actual.state == 0xcccc
        && !memcmp(actual.has, data->has, sizeof(actual.has))
        && !memcmp(actual.value, data->value, sizeof(actual.value))
        && io->program(io->context, dest, 0, 0x8888);
}

static unsigned
offset_commit_bank(struct info_io *io, struct offset_banks *state, unsigned status,
                   const struct nozzle_offsets *wanted)
{
    if (status != 0 && status != OFFSET_STORAGE_RECOVERY)
        return status;
    unsigned source = state->source, dest = 1-source;
    struct info_bank *data = state->banks + source;
    int ok;
    if (!memcmp(wanted, &state->latest, sizeof(*wanted))) {
        if (!status)
            return 0;
        // The new copy was verified and promoted before power was cut.
        if (state->base_crc != offset_bank_crc(data))
            return 3;
        if (!io->begin(io->context))
            return 2;
        ok = io->erase(io->context, dest);
    } else {
        if (wanted->revision != state->latest.revision + 1u || state->banks[dest].state == 0x8888)
            return 3;
        if (!io->begin(io->context))
            return 2;
        offset_bank_encode(data, wanted);
        ok = offset_program_bank(io, dest, data) && io->erase(io->context, source);
    }
    io->end(io->context);
    if (!ok || offset_read_banks(io, state) || memcmp(wanted, &state->latest, sizeof(*wanted)))
        return 4;
    return 0;
}

#endif
