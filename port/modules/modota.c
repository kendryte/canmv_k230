/* Copyright (c) 2025-2026, Canaan Bright Sight Co., Ltd
 *
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * CanMV MicroPython `ota` module — Pythonic binding for K230 OTA v2 (libk230_ota).
 *
 * Errors raise OSError(errno, "<K230 error name> (<code>)[: detail]") so that
 * `e.errno` works. Blocking HAL calls run with the GIL released; the progress
 * callback re-acquires it and runs under its own nlr frame, so an exception
 * (including KeyboardInterrupt) cancels the update cleanly and is re-raised
 * after the HAL has closed the session.
 */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "py/mperrno.h"
#include "py/mpthread.h"
#include "py/nlr.h"
#include "py/obj.h"
#include "py/runtime.h"

#include "k230_ota.h"

//| module: ota
//| """K230 OTA v2 A/B firmware update module."""
//| FLAG_DISABLE_WDT: int
//| FLAG_ALLOW_SPL: int
//| FLAG_REQUIRE_SIG: int
//| FLAG_ALLOW_PARTIAL: int
//| FLAG_FS_LOW_SPACE: int
//| SIG_NONE: int
//| SIG_ECDSA_P256: int
//| SIG_RSA2048_PSS: int
//| SIG_SM2: int
//| SLOT_EMPTY: int
//| SLOT_TRIAL: int
//| SLOT_GOOD: int
//| SLOT_BAD: int
//| def info() -> dict:
//|     """Return boot status and both A/B slots, including trial and filesystem state."""
//| def confirm() -> None:
//|     """Confirm the current trial boot and finalize its filesystem overlay."""
//| def rollback() -> None:
//|     """Revert the current trial update; reboot to switch A/B slots."""
//| def reboot() -> None:
//|     """Flush OTA storage and reboot the device; does not return on success."""
//| def fs_recover() -> None:
//|     """Apply or recover deferred filesystem overlays."""
//| def set_pubkey(algo: int | str, key_or_path: bytes | bytearray | memoryview | str) -> None:
//|     """Install a raw public key or key file for signature verification (one-shot per boot)."""
//| def apply_file(path: str, *, chunk_size: int = 65536, require_sig: bool = False, allow_spl: bool = False, disable_wdt: bool = False, allow_partial: bool = False, fs_low_space: bool = False, callback: Optional[Callable[[dict], Any]] = None) -> dict:
//|     """Install a local OTA package and return its commit result; callback receives progress dictionaries."""
//| class Session:
//|     """Stream an OTA package; uncommitted sessions are aborted on context exit."""
//|     def __init__(self, flags: int = 0, max_tries: int = 0, wdt_timeout_sec: int = 0, total_size: int = 0, fw_ver_str: Optional[str] = None, *, require_sig: bool = False, allow_spl: bool = False, disable_wdt: bool = False, allow_partial: bool = False, fs_low_space: bool = False) -> None:
//|         """Open an OTA session with optional flag and trial-boot settings."""
//|     def write(self, data: bytes | bytearray | memoryview) -> int:
//|         """Write a bytes-like chunk; abort the session if the write fails."""
//|     def progress(self) -> dict:
//|         """Return the current progress dictionary."""
//|     def commit(self) -> dict:
//|         """Verify and commit the update, returning its commit result dictionary."""
//|     def abort(self) -> None:
//|         """Abort an uncommitted session; safe to call more than once."""
//|     def __enter__(self) -> Session: ...
//|     def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool: ...

static int ota_err_to_errno(k230_ota_err_t err)
{
    switch (err) {
    case K230_OTA_ERR_INVALID_ARG:
    case K230_OTA_ERR_BAD_MAGIC:
    case K230_OTA_ERR_BAD_CRC:
    case K230_OTA_ERR_BOARD_MISMATCH: return MP_EINVAL;
    case K230_OTA_ERR_BUSY:           return MP_EBUSY;
    case K230_OTA_ERR_NO_SPACE:       return MP_ENOSPC;
    case K230_OTA_ERR_UNSUPPORTED:    return MP_EOPNOTSUPP;
    case K230_OTA_ERR_BAD_SIGNATURE:  return MP_EACCES;
    case K230_OTA_ERR_ROLLBACK_DENY:
    case K230_OTA_ERR_NOT_CONFIRMED:  return MP_EPERM;
    case K230_OTA_ERR_NO_GOOD_PEER:   return MP_ENOENT;
    case K230_OTA_ERR_NOT_STARTED:    return MP_EBADF;
    case K230_OTA_ERR_CANCELLED:      return MP_ECANCELED;
    default:                          return MP_EIO; /* IO, TRUNCATED, SHA256, META_COMMIT, FS_DEFERRED */
    }
}

NORETURN static void ota_raise_err(k230_ota_err_t err)
{
    char msg[200];
    const char *detail = NULL;

    switch (err) {
    case K230_OTA_ERR_NOT_CONFIRMED:
        detail = "booted slot is an unconfirmed trial (call ota.confirm() or ota.rollback()) or was rolled back (reboot first)";
        break;
    case K230_OTA_ERR_BUSY:
        detail = "another OTA session or an unresolved overlay transaction is active";
        break;
    default:
        break;
    }
    if (detail)
        snprintf(msg, sizeof(msg), "%s (%d): %s", k230_ota_err_str(err), (int)err, detail);
    else
        snprintf(msg, sizeof(msg), "%s (%d)", k230_ota_err_str(err), (int)err);

    mp_obj_t args[2] = {
        MP_OBJ_NEW_SMALL_INT(ota_err_to_errno(err)),
        mp_obj_new_str(msg, strlen(msg)),
    };
    nlr_raise(mp_obj_new_exception_args(&mp_type_OSError, 2, args));
}

NORETURN static void ota_raise_errno_msg(int eno, const char *msg)
{
    mp_obj_t args[2] = {
        MP_OBJ_NEW_SMALL_INT(eno),
        mp_obj_new_str(msg, strlen(msg)),
    };
    nlr_raise(mp_obj_new_exception_args(&mp_type_OSError, 2, args));
}

static k230_ota_sig_algo_t parse_algo_obj(mp_obj_t obj)
{
    if (mp_obj_is_int(obj)) {
        /* Range-check before narrowing: 2**32 + 1 must not alias SIG_ECDSA_P256 */
        mp_int_t v = mp_obj_get_int(obj);
        if (v < K230_OTA_SIG_NONE || v > K230_OTA_SIG_SM2)
            mp_raise_ValueError(MP_ERROR_TEXT("unknown signature algorithm"));
        return (k230_ota_sig_algo_t)v;
    }

    const char *s = mp_obj_str_get_str(obj);
    if (strcmp(s, "none") == 0)        return K230_OTA_SIG_NONE;
    if (strcmp(s, "ecdsa-p256") == 0)  return K230_OTA_SIG_ECDSA_P256;
    if (strcmp(s, "rsa2048-pss") == 0) return K230_OTA_SIG_RSA2048_PSS;
    if (strcmp(s, "sm2") == 0)         return K230_OTA_SIG_SM2;
    mp_raise_ValueError(MP_ERROR_TEXT("unknown signature algorithm"));
}

static mp_obj_t slot_str(uint8_t slot)
{
    return mp_obj_new_str((slot & 1) ? "B" : "A", 1);
}

static mp_obj_t build_progress_dict(const k230_ota_progress_t *p)
{
    mp_obj_t d = mp_obj_new_dict(9);
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_stage),          mp_obj_new_int_from_uint(p->stage));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_last_error),     mp_obj_new_int(p->last_error));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_bytes_received), mp_obj_new_int_from_ull(p->bytes_received));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_total_size),     mp_obj_new_int_from_ull(p->total_size));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_rtt_written),    mp_obj_new_int_from_ull(p->rtt_written));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_rtt_total),      mp_obj_new_int_from_ull(p->rtt_total));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_rtapp_written),  mp_obj_new_int_from_ull(p->rtapp_written));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_rtapp_total),    mp_obj_new_int_from_ull(p->rtapp_total));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_target_slot),    slot_str(p->target_slot));
    return d;
}

static mp_obj_t build_result_dict(const k230_ota_commit_result_t *res)
{
    bool fs_deferred = (res->flags & K230_OTA_RESULT_FLAG_FS_STAGED) != 0;
    bool spl_skipped = (res->flags & K230_OTA_RESULT_FLAG_SPL_SKIPPED) != 0;
    bool legacy_meta = (res->flags & K230_OTA_RESULT_FLAG_LEGACY_META) != 0;

    if (spl_skipped)
        mp_printf(&mp_plat_print, "ota: warning: package SPL differs from the installed one and was "
                                  "not written (pass allow_spl=True to update it)\n");
    if (legacy_meta)
        mp_printf(&mp_plat_print, "ota: warning: running SPL predates OTA v2; slot %s boots without "
                                  "trial boot or automatic rollback\n", (res->target_slot & 1) ? "B" : "A");

    mp_obj_t out = mp_obj_new_dict(7);
    mp_obj_dict_store(out, MP_OBJ_NEW_QSTR(MP_QSTR_target_slot),    slot_str(res->target_slot));
    mp_obj_dict_store(out, MP_OBJ_NEW_QSTR(MP_QSTR_new_fw_version), mp_obj_new_int_from_uint(res->new_fw_version));
    mp_obj_dict_store(out, MP_OBJ_NEW_QSTR(MP_QSTR_flags),          mp_obj_new_int_from_uint(res->flags));
    mp_obj_dict_store(out, MP_OBJ_NEW_QSTR(MP_QSTR_spl_written),
                      mp_obj_new_bool((res->flags & K230_OTA_RESULT_FLAG_SPL_WRITTEN) != 0));
    mp_obj_dict_store(out, MP_OBJ_NEW_QSTR(MP_QSTR_spl_skipped),    mp_obj_new_bool(spl_skipped));
    mp_obj_dict_store(out, MP_OBJ_NEW_QSTR(MP_QSTR_legacy_meta),    mp_obj_new_bool(legacy_meta));
    mp_obj_dict_store(out, MP_OBJ_NEW_QSTR(MP_QSTR_fs_deferred),    mp_obj_new_bool(fs_deferred));
    return out;
}

/* ==================== Module-Level Functions ==================== */

STATIC mp_obj_t mod_ota_info(void)
{
    k230_ota_info_t info;
    k230_ota_err_t err = k230_ota_get_info(&info);
    if (err != K230_OTA_OK)
        ota_raise_err(err);

    uint8_t booted = info.booted_slot & 1, preferred = info.preferred_slot & 1;
    mp_obj_t slot_objs[2];
    for (int i = 0; i < 2; i++) {
        const k230_ota_slot_info_t *s = &info.slots[i];
        const char *st_str = k230_ota_slot_state_str(s->state);
        char hex[65];
        for (int k = 0; k < 32; k++)
            snprintf(hex + k * 2, 3, "%02x", (unsigned)s->manifest_sha256[k]);

        mp_obj_t sd = mp_obj_new_dict(7);
        mp_obj_dict_store(sd, MP_OBJ_NEW_QSTR(MP_QSTR_state),           mp_obj_new_int_from_uint(s->state));
        mp_obj_dict_store(sd, MP_OBJ_NEW_QSTR(MP_QSTR_state_str),       mp_obj_new_str(st_str, strlen(st_str)));
        mp_obj_dict_store(sd, MP_OBJ_NEW_QSTR(MP_QSTR_fw_version),      mp_obj_new_int_from_uint(s->fw_version));
        mp_obj_dict_store(sd, MP_OBJ_NEW_QSTR(MP_QSTR_rollback_index),  mp_obj_new_int_from_uint(s->rollback_index));
        mp_obj_dict_store(sd, MP_OBJ_NEW_QSTR(MP_QSTR_tries_left),      mp_obj_new_int_from_uint(s->tries_left));
        mp_obj_dict_store(sd, MP_OBJ_NEW_QSTR(MP_QSTR_fw_ver_str),
                          mp_obj_new_str(s->fw_ver_str, strnlen(s->fw_ver_str, sizeof(s->fw_ver_str))));
        mp_obj_dict_store(sd, MP_OBJ_NEW_QSTR(MP_QSTR_manifest_sha256), mp_obj_new_str(hex, 64));
        slot_objs[i] = sd;
    }

    /* This boot is confirmed: GOOD slot and not an unsettled FS-only trial boot.
     * An FS-only update armed during this boot shows as fs_trial=True instead. */
    bool confirmed = info.slots[booted].state == K230_OTA_SLOT_GOOD &&
                     (info.fs_flags & K230_OTA_INFO_FLAG_FS_TRIAL_BOOT) == 0;
    /* Legacy SPL has no TRIAL state: a committed update shows as a GOOD preferred slot */
    bool pending = preferred != booted &&
                   (info.slots[preferred].state == K230_OTA_SLOT_TRIAL ||
                    (info.legacy_spl && info.slots[preferred].state == K230_OTA_SLOT_GOOD));

    mp_obj_t d = mp_obj_new_dict(17);
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_booted_slot),        slot_str(booted));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_target_slot),        slot_str(info.target_slot));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_preferred_slot),     slot_str(preferred));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_boot_reason),        mp_obj_new_int_from_uint(info.boot_reason));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_atag_valid),         mp_obj_new_bool(info.atag_valid != 0));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_wdt0_armed),         mp_obj_new_bool(info.wdt0_armed != 0));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_wdt_timeout_sec),    mp_obj_new_int_from_uint(info.wdt_timeout_sec));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_min_rollback_index), mp_obj_new_int_from_uint(info.min_rollback_index));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_meta_seq),           mp_obj_new_int_from_ull(info.meta_seq));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_boot_medium),        mp_obj_new_int_from_uint(info.boot_medium));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_legacy_spl),         mp_obj_new_bool(info.legacy_spl != 0));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_fs_trial),           mp_obj_new_bool((info.fs_flags & K230_OTA_INFO_FLAG_FS_TRIAL) != 0));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_fs_revert),          mp_obj_new_bool((info.fs_flags & K230_OTA_INFO_FLAG_FS_REVERT) != 0));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_fs_trial_boot),      mp_obj_new_bool((info.fs_flags & K230_OTA_INFO_FLAG_FS_TRIAL_BOOT) != 0));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_confirmed),          mp_obj_new_bool(confirmed));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_pending_update),     mp_obj_new_bool(pending));
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_slots),              mp_obj_new_tuple(2, slot_objs));
    return d;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_ota_info_obj, mod_ota_info);

/* Run a parameterless blocking HAL call with the GIL released. */
static void ota_call_nogil(k230_ota_err_t (*fn)(void))
{
    k230_ota_err_t err;
    MP_THREAD_GIL_EXIT();
    err = fn();
    MP_THREAD_GIL_ENTER();
    if (err != K230_OTA_OK)
        ota_raise_err(err);
}

STATIC mp_obj_t mod_ota_confirm(void)
{
    ota_call_nogil(k230_ota_confirm_boot);
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_ota_confirm_obj, mod_ota_confirm);

STATIC mp_obj_t mod_ota_rollback(void)
{
    ota_call_nogil(k230_ota_rollback);
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_ota_rollback_obj, mod_ota_rollback);

STATIC mp_obj_t mod_ota_fs_recover(void)
{
    ota_call_nogil(k230_ota_fs_recover);
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_ota_fs_recover_obj, mod_ota_fs_recover);

STATIC mp_obj_t mod_ota_reboot(void)
{
    ota_call_nogil(k230_ota_reboot); /* returns only on failure */
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_ota_reboot_obj, mod_ota_reboot);

STATIC mp_obj_t mod_ota_set_pubkey(size_t n_args, const mp_obj_t *args)
{
    k230_ota_sig_algo_t algo = parse_algo_obj(args[0]);
    k230_ota_err_t err;

    if (algo == K230_OTA_SIG_NONE || n_args < 2 || args[1] == mp_const_none)
        mp_raise_ValueError(MP_ERROR_TEXT("a key is required; the OTA public key cannot be cleared"));

    if (mp_obj_is_str(args[1])) {
        err = k230_ota_set_pubkey_file(algo, mp_obj_str_get_str(args[1]));
    } else {
        mp_buffer_info_t buf;
        mp_get_buffer_raise(args[1], &buf, MP_BUFFER_READ);
        err = k230_ota_set_pubkey(algo, buf.buf, buf.len);
    }

    if (err != K230_OTA_OK)
        ota_raise_err(err);
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(mod_ota_set_pubkey_obj, 1, 2, mod_ota_set_pubkey);

/* Progress trampoline: called by the HAL with the GIL released. */
typedef struct {
    mp_obj_t cb;    /* Python callable or mp_const_none */
    mp_obj_t exc;   /* exception raised by the callback, MP_OBJ_NULL if none */
} ota_py_cb_t;

static int ota_progress_trampoline(const k230_ota_progress_t *prog, void *user_data)
{
    ota_py_cb_t *c = (ota_py_cb_t *)user_data;
    int cancel = 0;

    MP_THREAD_GIL_ENTER();
    if (c->cb != mp_const_none) {
        nlr_buf_t nlr;
        if (nlr_push(&nlr) == 0) {
            mp_call_function_1(c->cb, build_progress_dict(prog));
            nlr_pop();
        } else {
            c->exc = MP_OBJ_FROM_PTR(nlr.ret_val);
            cancel = 1;
        }
    }
    /* A pending KeyboardInterrupt also cancels; it is raised after the HAL returns. */
    if (!cancel && MP_STATE_THREAD(mp_pending_exception) != MP_OBJ_NULL)
        cancel = 1;
    MP_THREAD_GIL_EXIT();
    return cancel;
}

static void ota_finish_cb_call(k230_ota_err_t err, const ota_py_cb_t *c)
{
    if (c->exc != MP_OBJ_NULL) {
        if (err != K230_OTA_OK)
            nlr_raise(c->exc);
        /* Raised by the final report after the commit: the update IS installed. */
        mp_printf(&mp_plat_print, "ota: progress callback raised after the commit (ignored):\n");
        mp_obj_print_exception(&mp_plat_print, c->exc);
    }
    if (err == K230_OTA_ERR_CANCELLED)
        mp_handle_pending(true); /* raises a pending KeyboardInterrupt, if that was the cause */
    if (err != K230_OTA_OK)
        ota_raise_err(err);
}

STATIC mp_obj_t mod_ota_apply_file(size_t n_args, const mp_obj_t *pos_args, mp_map_t *kw_args)
{
    enum {
        ARG_path, ARG_chunk_size, ARG_require_sig, ARG_allow_spl,
        ARG_disable_wdt, ARG_allow_partial, ARG_fs_low_space, ARG_callback
    };
    static const mp_arg_t allowed_args[] = {
        { MP_QSTR_path,          MP_ARG_REQUIRED | MP_ARG_OBJ, { .u_obj = mp_const_none } },
        { MP_QSTR_chunk_size,    MP_ARG_KW_ONLY  | MP_ARG_INT, { .u_int = 65536 } },
        { MP_QSTR_require_sig,   MP_ARG_KW_ONLY  | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_allow_spl,     MP_ARG_KW_ONLY  | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_disable_wdt,   MP_ARG_KW_ONLY  | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_allow_partial, MP_ARG_KW_ONLY  | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_fs_low_space,  MP_ARG_KW_ONLY  | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_callback,      MP_ARG_KW_ONLY  | MP_ARG_OBJ,  { .u_obj = mp_const_none } },
    };

    mp_arg_val_t args[MP_ARRAY_SIZE(allowed_args)];
    mp_arg_parse_all(n_args, pos_args, kw_args, MP_ARRAY_SIZE(allowed_args), allowed_args, args);

    const char *path = mp_obj_str_get_str(args[ARG_path].u_obj);
    mp_int_t chunk_sz = args[ARG_chunk_size].u_int;
    if (chunk_sz <= 0)
        mp_raise_ValueError(MP_ERROR_TEXT("chunk_size must be > 0"));

    mp_obj_t cb_obj = args[ARG_callback].u_obj;
    if (cb_obj != mp_const_none && !mp_obj_is_callable(cb_obj))
        mp_raise_TypeError(MP_ERROR_TEXT("callback must be callable"));

    k230_ota_opts_t opts;
    memset(&opts, 0, sizeof(opts));
    if (args[ARG_require_sig].u_bool)   opts.flags |= K230_OTA_FLAG_REQUIRE_SIG;
    if (args[ARG_allow_spl].u_bool)     opts.flags |= K230_OTA_FLAG_ALLOW_SPL;
    if (args[ARG_disable_wdt].u_bool)   opts.flags |= K230_OTA_FLAG_DISABLE_WDT;
    if (args[ARG_allow_partial].u_bool) opts.flags |= K230_OTA_FLAG_ALLOW_PARTIAL;
    if (args[ARG_fs_low_space].u_bool)  opts.flags |= K230_OTA_FLAG_FS_LOW_SPACE;

    ota_py_cb_t cbc = { .cb = cb_obj, .exc = MP_OBJ_NULL };
    k230_ota_commit_result_t res;
    memset(&res, 0, sizeof(res));

    MP_THREAD_GIL_EXIT();
    k230_ota_err_t err = k230_ota_apply_file(path, (size_t)chunk_sz, &opts,
                                             ota_progress_trampoline, &cbc, &res);
    MP_THREAD_GIL_ENTER();

    ota_finish_cb_call(err, &cbc);
    return build_result_dict(&res);
}
STATIC MP_DEFINE_CONST_FUN_OBJ_KW(mod_ota_apply_file_obj, 1, mod_ota_apply_file);

/* ==================== Streaming Session Class ==================== */

typedef struct _py_ota_session_obj_t {
    mp_obj_base_t base;
    k230_ota_t   *ctx;       /* NULL once committed or aborted */
    bool          busy;      /* a blocking call runs with the GIL released */
} py_ota_session_obj_t;

STATIC const mp_obj_type_t py_ota_session_type;

static void session_check(py_ota_session_obj_t *self)
{
    if (self->busy)
        ota_raise_errno_msg(MP_EBUSY, "BUSY: session is in use by another thread");
    if (!self->ctx)
        ota_raise_err(K230_OTA_ERR_NOT_STARTED);
}

static void session_abort(py_ota_session_obj_t *self, bool release_gil)
{
    k230_ota_t *ctx = self->ctx;
    if (!ctx || self->busy)
        return;
    self->ctx = NULL;
    if (release_gil) {
        self->busy = true;
        MP_THREAD_GIL_EXIT();
        k230_ota_abort(ctx);
        MP_THREAD_GIL_ENTER();
        self->busy = false;
    } else {
        k230_ota_abort(ctx);
    }
}

STATIC mp_obj_t py_ota_session_make_new(const mp_obj_type_t *type,
                                        size_t n_args, size_t n_kw,
                                        const mp_obj_t *all_args)
{
    enum {
        ARG_flags, ARG_max_tries, ARG_wdt_timeout_sec, ARG_total_size, ARG_fw_ver_str,
        ARG_require_sig, ARG_allow_spl, ARG_disable_wdt, ARG_allow_partial, ARG_fs_low_space
    };
    static const mp_arg_t allowed_args[] = {
        { MP_QSTR_flags,           MP_ARG_INT,  { .u_int = 0 } },
        { MP_QSTR_max_tries,       MP_ARG_INT,  { .u_int = 0 } },
        { MP_QSTR_wdt_timeout_sec, MP_ARG_INT,  { .u_int = 0 } },
        { MP_QSTR_total_size,      MP_ARG_INT,  { .u_int = 0 } },
        { MP_QSTR_fw_ver_str,      MP_ARG_OBJ,  { .u_obj = mp_const_none } },
        { MP_QSTR_require_sig,     MP_ARG_KW_ONLY | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_allow_spl,       MP_ARG_KW_ONLY | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_disable_wdt,     MP_ARG_KW_ONLY | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_allow_partial,   MP_ARG_KW_ONLY | MP_ARG_BOOL, { .u_bool = false } },
        { MP_QSTR_fs_low_space,    MP_ARG_KW_ONLY | MP_ARG_BOOL, { .u_bool = false } },
    };

    mp_arg_val_t args[MP_ARRAY_SIZE(allowed_args)];
    mp_arg_parse_all_kw_array(n_args, n_kw, all_args, MP_ARRAY_SIZE(allowed_args), allowed_args, args);

    mp_int_t flags_in = args[ARG_flags].u_int;
    if (flags_in < 0 || (mp_uint_t)flags_in > UINT32_MAX)
        mp_raise_ValueError(MP_ERROR_TEXT("flags must be 0..0xFFFFFFFF"));
    mp_int_t max_tries = args[ARG_max_tries].u_int;
    if (max_tries < 0 || max_tries > 255)
        mp_raise_ValueError(MP_ERROR_TEXT("max_tries must be 0..255"));
    mp_int_t wdt_sec = args[ARG_wdt_timeout_sec].u_int;
    if (wdt_sec != 0 && (wdt_sec < 10 || wdt_sec > 65535))
        mp_raise_ValueError(MP_ERROR_TEXT("wdt_timeout_sec must be 0 (default) or 10..65535"));
    mp_int_t total_size = args[ARG_total_size].u_int;
    if (total_size < 0)
        mp_raise_ValueError(MP_ERROR_TEXT("total_size must be >= 0"));

    k230_ota_opts_t opts;
    memset(&opts, 0, sizeof(opts));
    opts.flags = (uint32_t)flags_in;
    if (args[ARG_require_sig].u_bool)   opts.flags |= K230_OTA_FLAG_REQUIRE_SIG;
    if (args[ARG_allow_spl].u_bool)     opts.flags |= K230_OTA_FLAG_ALLOW_SPL;
    if (args[ARG_disable_wdt].u_bool)   opts.flags |= K230_OTA_FLAG_DISABLE_WDT;
    if (args[ARG_allow_partial].u_bool) opts.flags |= K230_OTA_FLAG_ALLOW_PARTIAL;
    if (args[ARG_fs_low_space].u_bool)  opts.flags |= K230_OTA_FLAG_FS_LOW_SPACE;
    opts.max_tries = (uint8_t)max_tries;
    opts.wdt_timeout_sec = (uint16_t)wdt_sec;
    opts.total_size = (uint64_t)total_size;
    if (args[ARG_fw_ver_str].u_obj != mp_const_none) {
        const char *vs = mp_obj_str_get_str(args[ARG_fw_ver_str].u_obj);
        strncpy(opts.fw_ver_str, vs, sizeof(opts.fw_ver_str) - 1);
    }

    /* Allocate first so a MemoryError cannot leak an open session. */
    py_ota_session_obj_t *self = m_new_obj_with_finaliser(py_ota_session_obj_t);
    self->base.type = type;
    self->ctx = NULL;
    self->busy = true;

    k230_ota_err_t err = K230_OTA_OK;
    k230_ota_t *ctx;
    MP_THREAD_GIL_EXIT();
    ctx = k230_ota_begin(&opts, &err);
    MP_THREAD_GIL_ENTER();
    self->busy = false;
    if (!ctx)
        ota_raise_err(err);
    self->ctx = ctx;
    return MP_OBJ_FROM_PTR(self);
}

STATIC mp_obj_t py_ota_session_write(mp_obj_t self_in, mp_obj_t data_in)
{
    py_ota_session_obj_t *self = MP_OBJ_TO_PTR(self_in);
    session_check(self);

    mp_buffer_info_t buf;
    mp_get_buffer_raise(data_in, &buf, MP_BUFFER_READ);
    if (buf.len == 0)
        return MP_OBJ_NEW_SMALL_INT(0);

    k230_ota_err_t err;
    self->busy = true;
    MP_THREAD_GIL_EXIT();
    err = k230_ota_write(self->ctx, buf.buf, buf.len);
    MP_THREAD_GIL_ENTER();
    self->busy = false;

    if (err != K230_OTA_OK) {
        /* The kernel session is unusable after a failed write: release it now
         * so the next begin() is not refused with EBUSY. */
        session_abort(self, true);
        ota_raise_err(err);
    }
    return mp_obj_new_int_from_uint(buf.len);
}
STATIC MP_DEFINE_CONST_FUN_OBJ_2(py_ota_session_write_obj, py_ota_session_write);

STATIC mp_obj_t py_ota_session_progress(mp_obj_t self_in)
{
    py_ota_session_obj_t *self = MP_OBJ_TO_PTR(self_in);
    if (!self->busy && !self->ctx)
        ota_raise_err(K230_OTA_ERR_NOT_STARTED);
    k230_ota_progress_t prog;
    k230_ota_err_t err = k230_ota_get_progress(self->busy ? NULL : self->ctx, &prog);
    if (err != K230_OTA_OK)
        ota_raise_err(err);
    return build_progress_dict(&prog);
}
STATIC MP_DEFINE_CONST_FUN_OBJ_1(py_ota_session_progress_obj, py_ota_session_progress);

STATIC mp_obj_t py_ota_session_commit(mp_obj_t self_in)
{
    py_ota_session_obj_t *self = MP_OBJ_TO_PTR(self_in);
    session_check(self);

    k230_ota_t *ctx = self->ctx;
    k230_ota_commit_result_t res;
    k230_ota_err_t err;
    memset(&res, 0, sizeof(res));

    self->busy = true;
    MP_THREAD_GIL_EXIT();
    err = k230_ota_commit(ctx, &res);
    k230_ota_abort(ctx); /* frees ctx; aborts the kernel session only if not committed */
    MP_THREAD_GIL_ENTER();
    self->ctx = NULL;
    self->busy = false;

    if (err != K230_OTA_OK)
        ota_raise_err(err);
    return build_result_dict(&res);
}
STATIC MP_DEFINE_CONST_FUN_OBJ_1(py_ota_session_commit_obj, py_ota_session_commit);

STATIC mp_obj_t py_ota_session_abort(mp_obj_t self_in)
{
    py_ota_session_obj_t *self = MP_OBJ_TO_PTR(self_in);
    /* Another thread is inside write()/commit() with the GIL released: aborting
     * now would free the context under it, and silently doing nothing would let
     * the caller believe the session is gone. */
    if (self->busy)
        ota_raise_errno_msg(MP_EBUSY, "BUSY: session is in use by another thread");
    session_abort(self, true);
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_1(py_ota_session_abort_obj, py_ota_session_abort);

STATIC mp_obj_t py_ota_session_del(mp_obj_t self_in)
{
    /* Finaliser runs inside the GC: never release the GIL here. */
    session_abort(MP_OBJ_TO_PTR(self_in), false);
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_1(py_ota_session_del_obj, py_ota_session_del);

STATIC mp_obj_t py_ota_session_exit(size_t n_args, const mp_obj_t *args)
{
    (void)n_args;
    /* Anything not committed by the end of the `with` block is aborted. */
    session_abort(MP_OBJ_TO_PTR(args[0]), true);
    return mp_const_false;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(py_ota_session_exit_obj, 4, 4, py_ota_session_exit);

STATIC const mp_rom_map_elem_t py_ota_session_locals_dict_table[] = {
    { MP_ROM_QSTR(MP_QSTR_write),     MP_ROM_PTR(&py_ota_session_write_obj) },
    { MP_ROM_QSTR(MP_QSTR_progress),  MP_ROM_PTR(&py_ota_session_progress_obj) },
    { MP_ROM_QSTR(MP_QSTR_commit),    MP_ROM_PTR(&py_ota_session_commit_obj) },
    { MP_ROM_QSTR(MP_QSTR_abort),     MP_ROM_PTR(&py_ota_session_abort_obj) },
    { MP_ROM_QSTR(MP_QSTR___del__),   MP_ROM_PTR(&py_ota_session_del_obj) },
    { MP_ROM_QSTR(MP_QSTR___enter__), MP_ROM_PTR(&mp_identity_obj) },
    { MP_ROM_QSTR(MP_QSTR___exit__),  MP_ROM_PTR(&py_ota_session_exit_obj) },
};
STATIC MP_DEFINE_CONST_DICT(py_ota_session_locals_dict, py_ota_session_locals_dict_table);

STATIC MP_DEFINE_CONST_OBJ_TYPE(
    py_ota_session_type,
    MP_QSTR_Session,
    MP_TYPE_FLAG_NONE,
    make_new, py_ota_session_make_new,
    locals_dict, &py_ota_session_locals_dict
);

/* ==================== Module Definition ==================== */

STATIC const mp_rom_map_elem_t ota_module_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__),          MP_ROM_QSTR(MP_QSTR_ota) },
    { MP_ROM_QSTR(MP_QSTR_info),              MP_ROM_PTR(&mod_ota_info_obj) },
    { MP_ROM_QSTR(MP_QSTR_confirm),           MP_ROM_PTR(&mod_ota_confirm_obj) },
    { MP_ROM_QSTR(MP_QSTR_rollback),          MP_ROM_PTR(&mod_ota_rollback_obj) },
    { MP_ROM_QSTR(MP_QSTR_reboot),            MP_ROM_PTR(&mod_ota_reboot_obj) },
    { MP_ROM_QSTR(MP_QSTR_fs_recover),        MP_ROM_PTR(&mod_ota_fs_recover_obj) },
    { MP_ROM_QSTR(MP_QSTR_set_pubkey),        MP_ROM_PTR(&mod_ota_set_pubkey_obj) },
    { MP_ROM_QSTR(MP_QSTR_apply_file),        MP_ROM_PTR(&mod_ota_apply_file_obj) },
    { MP_ROM_QSTR(MP_QSTR_Session),           MP_ROM_PTR(&py_ota_session_type) },

    { MP_ROM_QSTR(MP_QSTR_FLAG_DISABLE_WDT),  MP_ROM_INT(K230_OTA_FLAG_DISABLE_WDT) },
    { MP_ROM_QSTR(MP_QSTR_FLAG_ALLOW_SPL),    MP_ROM_INT(K230_OTA_FLAG_ALLOW_SPL) },
    { MP_ROM_QSTR(MP_QSTR_FLAG_REQUIRE_SIG),  MP_ROM_INT(K230_OTA_FLAG_REQUIRE_SIG) },
    { MP_ROM_QSTR(MP_QSTR_FLAG_ALLOW_PARTIAL),MP_ROM_INT(K230_OTA_FLAG_ALLOW_PARTIAL) },
    { MP_ROM_QSTR(MP_QSTR_FLAG_FS_LOW_SPACE), MP_ROM_INT(K230_OTA_FLAG_FS_LOW_SPACE) },

    { MP_ROM_QSTR(MP_QSTR_SIG_NONE),          MP_ROM_INT(K230_OTA_SIG_NONE) },
    { MP_ROM_QSTR(MP_QSTR_SIG_ECDSA_P256),    MP_ROM_INT(K230_OTA_SIG_ECDSA_P256) },
    { MP_ROM_QSTR(MP_QSTR_SIG_RSA2048_PSS),   MP_ROM_INT(K230_OTA_SIG_RSA2048_PSS) },
    { MP_ROM_QSTR(MP_QSTR_SIG_SM2),           MP_ROM_INT(K230_OTA_SIG_SM2) },

    { MP_ROM_QSTR(MP_QSTR_SLOT_EMPTY),        MP_ROM_INT(K230_OTA_SLOT_EMPTY) },
    { MP_ROM_QSTR(MP_QSTR_SLOT_TRIAL),        MP_ROM_INT(K230_OTA_SLOT_TRIAL) },
    { MP_ROM_QSTR(MP_QSTR_SLOT_GOOD),         MP_ROM_INT(K230_OTA_SLOT_GOOD) },
    { MP_ROM_QSTR(MP_QSTR_SLOT_BAD),          MP_ROM_INT(K230_OTA_SLOT_BAD) },
};
STATIC MP_DEFINE_CONST_DICT(ota_module_globals, ota_module_globals_table);

const mp_obj_module_t ota_module = {
    .base    = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&ota_module_globals,
};

MP_REGISTER_MODULE(MP_QSTR_ota, ota_module);
