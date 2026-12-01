/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Reuse the factory hour counter's SRAM writer and all-OFF gate. */
#include "inventure_nozzle_offsets_bank.h"
#line 42000 "inventure_nozzle_offsets.inc"

DECL_CONSTANT("INVENTURE_NOZZLE_OFFSETS_ABI", 1);
DECL_CONSTANT("INVENTURE_NOZZLE_OFFSETS_BANKS_ABI", 1);
DECL_CONSTANT("INVENTURE_NOZZLE_OFFSETS_BASE", 0x08008000u);
static const struct nozzle_offsets_record *const offset_journal = (void *)NOZZLE_OFFSETS_BASE;
static struct nozzle_offsets stored_offsets;
static unsigned offset_next;
static uint16_t offset_flash_kib, offset_device_id;
static uint32_t offset_identity;
static uint8_t offset_storage;
static struct nozzle_offsets offset_wanted;
static struct timer offset_timer;
static struct task_wake offset_wake;
static unsigned offset_write_result;

static struct info_io
offset_bank_io(struct info_flash_context *ctx)
{
    return (struct info_io){{(void *)0x08008000u, (void *)0x0800c000u},
        info_begin, info_end, info_erase, info_program, ctx};
}

void
nozzle_offsets_init(void)
{
    uint32_t serial = 0;
    int hardware;
    offset_flash_kib = *(volatile uint16_t *)0x1fff7a22u;
    offset_device_id = *(volatile uint32_t *)0xe0042000u & 0xfffu;
    if (!info_target_supported()) {
        offset_storage = 7;
        return;
    }
    if (!info_read_identity(&serial, &hardware) || !serial || serial == 0xffffffffu) {
        offset_storage = 6;
        return;
    }
    const uint8_t *uid = (const void *)0x1fff7a10u;
    uint32_t crc = 0xffffffffu;
    for (unsigned i = 0; i < 12; i++)
        crc = info_crc_byte(crc, uid[i]);
    offset_identity = crc ^ serial;
    if (offset_flash_kib == 256) {
        struct info_io io = offset_bank_io(NULL);
        struct offset_banks banks;
        offset_storage = offset_read_banks(&io, &banks);
        stored_offsets = banks.latest;
        return;
    }
    // Keep the existing journal on previously supported 1 MiB boards.
    offset_storage = nozzle_offsets_scan(offset_journal, NOZZLE_OFFSETS_SLOTS,
                                          &stored_offsets, &offset_next) ? 0 : 4;
}
DECL_INIT(nozzle_offsets_init);

static void
nozzle_offsets_report(uint32_t token, uint8_t status)
{
    const struct nozzle_offsets *s = &stored_offsets;
    sendf("inventure_nozzle_offsets_state token=%u status=%c board_id=%u revision=%u flags=%c px=%i py=%i pz=%i ox=%i oy=%i",
          token, status, offset_identity, s->revision, s->flags,
          s->pad[0], s->pad[1], s->pad[2], s->oem[0], s->oem[1]);
}

void
command_inventure_nozzle_offsets_query(uint32_t *args)
{
    if (offset_flash_kib == 256 && offset_storage != 6 && offset_storage != 7)
        nozzle_offsets_init();
    nozzle_offsets_report(args[0], offset_storage);
}
DECL_COMMAND_FLAGS(command_inventure_nozzle_offsets_query, HF_IN_SHUTDOWN,
                   "inventure_nozzle_offsets_query token=%u");

void
command_inventure_nozzle_offsets_storage_query(uint32_t *args)
{
    unsigned backend = offset_storage == 7 ? 0 : (offset_flash_kib == 256 ? 1 : 2);
    sendf("inventure_nozzle_offsets_storage token=%u flash_kib=%hu dev_id=%hu backend=%c",
          args[0], offset_flash_kib, offset_device_id, backend);
}
DECL_COMMAND_FLAGS(command_inventure_nozzle_offsets_storage_query, HF_IN_SHUTDOWN,
                   "inventure_nozzle_offsets_storage_query token=%u");

static int
nozzle_offsets_program(void *context, unsigned offset, uint16_t value)
{
    const struct nozzle_offsets_record *slot = context;
    return info_flash_hw(0, (uintptr_t)slot + offset, value, 0);
}

static uint_fast8_t
nozzle_offsets_event(struct timer *timer)
{
    (void)timer;
    sched_wake_task(&offset_wake);
    return SF_DONE;
}

void
nozzle_offsets_task(void)
{
    if (!sched_check_wake(&offset_wake) || !offset_write_pending)
        return;
    struct info_flash_context flash;
    struct info_io io = offset_bank_io(&flash);
    struct offset_banks banks;
    unsigned status = offset_read_banks(&io, &banks);
    offset_write_result = offset_commit_bank(&io, &banks, status, &offset_wanted);
    offset_write_pending = 0;
}
DECL_TASK(nozzle_offsets_task);

void
command_inventure_nozzle_offsets_write(uint32_t *args)
{
    uint32_t token = args[0];
    if (offset_storage == 6 || offset_storage == 7) {
        nozzle_offsets_report(token, offset_storage);
        return;
    }
    struct nozzle_offsets wanted = {
        args[2] + 1u, args[3],
        {(int32_t)args[4], (int32_t)args[5], (int32_t)args[6]},
        {(int32_t)args[7], (int32_t)args[8]},
    };
    if (args[1] != offset_identity || args[2] > OFFSET_BANK_MAX_REVISION
        || !nozzle_offsets_valid(&wanted)) {
        nozzle_offsets_report(token, 3);
        return;
    }
    if (offset_flash_kib == 256) {
        if (info_request.active || offset_write_pending || !info_idle()) {
            nozzle_offsets_report(token, 2);
            return;
        }
        struct info_io io = offset_bank_io(NULL);
        struct offset_banks banks;
        unsigned status = offset_read_banks(&io, &banks);
        stored_offsets = banks.latest;
        if (status == 0 && args[2] == banks.latest.revision
            && wanted.flags == banks.latest.flags
            && !memcmp(wanted.pad, banks.latest.pad, sizeof(wanted.pad))
            && !memcmp(wanted.oem, banks.latest.oem, sizeof(wanted.oem))) {
            nozzle_offsets_report(token, 0);
            return;
        }
        if (status && status != OFFSET_STORAGE_RECOVERY) {
            nozzle_offsets_report(token, status);
            return;
        }
        if (wanted.revision > OFFSET_BANK_MAX_REVISION) {
            nozzle_offsets_report(token, 8);
            return;
        }
        if (offset_write_result > 2 && !memcmp(&offset_wanted, &wanted, sizeof(wanted))) {
            nozzle_offsets_report(token, offset_write_result);
            return;
        }
        // Acknowledge over UART before entering the Flash stall window,
        // as the factory minutes command does. The task re-checks OFF.
        offset_wanted = wanted;
        offset_write_pending = 1;
        offset_timer.func = nozzle_offsets_event;
        offset_timer.waketime = timer_read_time() + MS(350);
        sched_add_timer(&offset_timer);
        nozzle_offsets_report(token, 11);
        return;
    }
    if (offset_storage || args[2] != stored_offsets.revision) {
        nozzle_offsets_report(token, offset_storage ? offset_storage : 3);
        return;
    }
    if (wanted.flags == stored_offsets.flags
        && !memcmp(wanted.pad, stored_offsets.pad, sizeof(wanted.pad))
        && !memcmp(wanted.oem, stored_offsets.oem, sizeof(wanted.oem))) {
        nozzle_offsets_report(token, 0);
        return;
    }
    if (offset_next == NOZZLE_OFFSETS_SLOTS) {
        nozzle_offsets_report(token, 8);
        return;
    }
    struct info_flash_context flash;
    if (info_request.active || !info_begin(&flash)) {
        nozzle_offsets_report(token, 2);
        return;
    }
    const struct nozzle_offsets_record *slot = offset_journal + offset_next;
    int ok = nozzle_offsets_append(slot, &wanted, nozzle_offsets_program, (void *)slot);
    info_end(&flash);
    if (ok) {
        stored_offsets = wanted;
        offset_next++;
    } else {
        nozzle_offsets_init();
    }
    nozzle_offsets_report(token, ok ? 0 : 4);
}
DECL_COMMAND(command_inventure_nozzle_offsets_write,
             "inventure_nozzle_offsets_write token=%u board_id=%u expected=%u flags=%c px=%i py=%i pz=%i ox=%i oy=%i");
