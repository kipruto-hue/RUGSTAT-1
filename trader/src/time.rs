//! ts_utc_ms + local_ts helpers (fixed offset; Africa/Nairobi = +180 min, no DST).
use std::time::{SystemTime, UNIX_EPOCH};

pub fn now_ms() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as i64).unwrap_or(0)
}

fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// Returns (local_ts ISO-8601 with offset, local_hour, local_dow 1=Mon..7=Sun)
pub fn stamp(ts_ms: i64, offset_min: i32) -> (String, i16, i16) {
    let local = ts_ms + offset_min as i64 * 60_000;
    let days = local.div_euclid(86_400_000);
    let ms_of_day = local.rem_euclid(86_400_000);
    let (y, m, d) = civil_from_days(days);
    let h = ms_of_day / 3_600_000;
    let mi = (ms_of_day / 60_000) % 60;
    let s = (ms_of_day / 1000) % 60;
    let ms = ms_of_day % 1000;
    let sign = if offset_min >= 0 { '+' } else { '-' };
    let oa = offset_min.abs();
    let dow = ((days + 3).rem_euclid(7) + 1) as i16; // 1970-01-01 was a Thursday
    (
        format!("{y:04}-{m:02}-{d:02}T{h:02}:{mi:02}:{s:02}.{ms:03}{sign}{:02}:{:02}", oa / 60, oa % 60),
        h as i16,
        dow,
    )
}

#[cfg(test)]
mod tests {
    #[test]
    fn nairobi_stamp() {
        let (s, h, d) = super::stamp(1_764_424_980_123, 180);
        assert_eq!(s, "2025-11-29T17:03:00.123+03:00");
        assert_eq!(h, 17);
        assert_eq!(d, 6);
    }
}
