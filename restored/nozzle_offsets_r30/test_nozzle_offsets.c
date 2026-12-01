/* SPDX-License-Identifier: GPL-3.0-or-later */
#include <assert.h>
#include <stdio.h>
#include "inventure_nozzle_offsets_bank.h"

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

static void check_legacy(void)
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

struct factory {
    uint8_t bytes[2][INFO_BANK_SIZE];
    unsigned operations, cut, tear, entered;
    int busy;
};

static int begin(void *context)
{
    struct factory *f = context;
    if (f->busy)
        return 0;
    assert(!f->entered);
    f->entered = 1;
    return 1;
}

static void end(void *context)
{
    struct factory *f = context;
    assert(f->entered);
    f->entered = 0;
}

static int erase(void *context, unsigned bank)
{
    struct factory *f = context;
    assert(f->entered && bank < 2);
    int cut = ++f->operations == f->cut;
    size_t size = cut ? (f->tear == 1 ? 11 : f->tear == 2 ? INFO_BANK_SIZE : 0) : INFO_BANK_SIZE;
    memset(f->bytes[bank], 0xff, size);
    return !cut;
}

static int program_bank(void *context, unsigned bank, unsigned address, uint16_t value)
{
    struct factory *f = context;
    assert(f->entered && bank < 2 && !(address & 1u) && address < INFO_BANK_SIZE - 1);
    uint8_t *p = f->bytes[bank] + address;
    assert((info_u16(p) & value) == value);
    int cut = ++f->operations == f->cut;
    if (cut && f->tear == 1) {
        p[0] &= value | 0xaa;
        p[1] &= (value >> 8) | 0xaa;
    } else if (!cut || f->tear == 2) {
        p[0] &= value;
        p[1] &= value >> 8;
    }
    return !cut;
}

static unsigned update(struct info_io *io, const struct nozzle_offsets *wanted)
{
    struct offset_banks state;
    unsigned status = offset_read_banks(io, &state);
    return offset_commit_bank(io, &state, status, wanted);
}

static void check_banks(void)
{
    struct factory f = {0};
    struct info_io io = {{f.bytes[0], f.bytes[1]}, begin, end, erase, program_bank, &f};
    struct info_bank factory = {0};
    memset(f.bytes, 0xff, sizeof(f.bytes));
    for (unsigned id = 0; id < INFO_SLOTS; id++) {
        if (id >= OFFSET_BANK_FIRST && id < OFFSET_BANK_FIRST + OFFSET_BANK_WORDS)
            continue;
        factory.has[id] = 1;
        for (unsigned i = 0; i < info_lengths[id]; i++)
            factory.value[id][i] = id * 121 + i;
    }
    info_put32(factory.value[0], 12345);
    assert(begin(&f) && offset_program_bank(&io, 0, &factory));
    end(&f);
    struct nozzle_offsets first = {1, 5, {-10950000, 451562, 1635287}, {0, 0}};
    struct nozzle_offsets second = {2, 11, {-10950000, 451562, 1635287}, {230000, -400000}};
    struct offset_banks state;
    assert(!offset_read_banks(&io, &state) && !state.latest.flags);
    uint8_t snapshots[2][2][INFO_BANK_SIZE];
    unsigned writes[2], cases = 0;
    for (unsigned i = 0; i < 2; i++) {
        memcpy(snapshots[i], f.bytes, sizeof(f.bytes));
        f.operations = 0;
        assert(!update(&io, i ? &second : &first));
        writes[i] = f.operations;
    }
    for (unsigned i = 0; i < 2; i++) {
        const struct nozzle_offsets *value = i ? &second : &first;
        for (unsigned cut = 1; cut <= writes[i]; cut++) {
            for (unsigned tear = 0; tear < 3; tear++) {
                memcpy(f.bytes, snapshots[i], sizeof(f.bytes));
                f.operations = 0;
                f.cut = cut;
                f.tear = tear;
                assert(update(&io, value) == 4 && !f.entered);
                unsigned status = offset_read_banks(&io, &state);
                assert((!status || status == OFFSET_STORAGE_RECOVERY) && state.latest.revision >= i);
                f.cut = 0;
                assert(!update(&io, value));
                assert(!offset_read_banks(&io, &state));
                assert(!memcmp(&state.latest, value, sizeof(*value)));
                assert(offset_bank_other_settings_equal(state.banks + state.source, &factory));
                cases++;
            }
        }
    }
    unsigned source = state.source;
    uint32_t crc = info_settings_crc(state.banks + source);
    // Both clients use the same Flash sectors. The existing factory counter
    // can exchange the banks without changing the saved nozzle revision.
    assert(info_commit(&io, source, 12345, 12465, crc) == 0);
    assert(!offset_read_banks(&io, &state) && state.source == 1-source);
    assert(info_u32(state.banks[state.source].value[0]) == 12465);
    assert(!memcmp(&state.latest, &second, sizeof(second)));
    f.busy = 1;
    second.revision++;
    unsigned operations = f.operations;
    assert(update(&io, &second) == 2 && operations == f.operations);
    f.busy = 0;
    // An occupied but unrecognized reserved ID survives untouched.
    memset(f.bytes, 0xff, sizeof(f.bytes));
    factory.has[OFFSET_BANK_FIRST + 4] = 1;
    assert(begin(&f) && offset_program_bank(&io, 0, &factory));
    end(&f);
    operations = f.operations;
    assert(update(&io, &first) == OFFSET_STORAGE_RECORDS && operations == f.operations);
    printf("PASS %u factory-bank power-cut cases, minutes, unrelated records, idle gate and conflicts\n", cases);
}

int main(void)
{
    check_legacy();
    check_banks();
}
