mod agenda;
mod article;
#[cfg(windows)]
mod ble;
mod calendar_db;
#[cfg(windows)]
mod credentials;
mod database;
mod dates;
#[cfg(windows)]
mod desktop_loop;
#[cfg(windows)]
mod forms;
mod headlines;
mod ics;
#[cfg(windows)]
mod mascot;
mod mix;
mod model_codec;
#[cfg(windows)]
mod model_http;
mod news_batches;
mod news_queue;
mod notes;
#[cfg(windows)]
mod panel;
#[cfg(windows)]
mod pet;
mod recommend;
mod recurrence;
#[cfg(windows)]
mod region;
mod schedule;
#[cfg(windows)]
mod settings;
#[cfg(windows)]
mod shell;
mod storage;
mod wechat;
mod wechat_db;
use pyo3::prelude::*;

mod calendar_wire;
mod touch;

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(calendar_wire::pack_pixels, module)?)?;
    module.add_function(wrap_pyfunction!(calendar_wire::frame_packets, module)?)?;
    module.add_function(wrap_pyfunction!(calendar_wire::snapshot_packets, module)?)?;
    module.add_class::<touch::FrameDecoder>()?;
    module.add_function(wrap_pyfunction!(touch::request_chunks, module)?)?;
    module.add_class::<schedule::NewsSchedule>()?;
    module.add_class::<schedule::CollectionSchedule>()?;
    module.add_class::<headlines::HeadlineIndex>()?;
    module.add_function(wrap_pyfunction!(headlines::estimate_tokens, module)?)?;
    module.add_function(wrap_pyfunction!(recurrence::occurrence_days, module)?)?;
    module.add_function(wrap_pyfunction!(mix::mix_order, module)?)?;
    module.add_function(wrap_pyfunction!(storage::save_snapshot, module)?)?;
    module.add_function(wrap_pyfunction!(notes::panel_order, module)?)?;
    module.add_function(wrap_pyfunction!(notes::retired_ids, module)?)?;
    module.add_function(wrap_pyfunction!(notes::acknowledge, module)?)?;
    module.add_function(wrap_pyfunction!(article::article_body, module)?)?;
    module.add_function(wrap_pyfunction!(article::clip_utf8, module)?)?;
    module.add_function(wrap_pyfunction!(article::split_article, module)?)?;
    module.add_function(wrap_pyfunction!(news_queue::merge_feeds, module)?)?;
    module.add_function(wrap_pyfunction!(news_queue::retained_news, module)?)?;
    module.add_function(wrap_pyfunction!(news_queue::merge_read, module)?)?;
    module.add_function(wrap_pyfunction!(dates::relative_day, module)?)?;
    module.add_function(wrap_pyfunction!(dates::week_context, module)?)?;
    module.add_function(wrap_pyfunction!(dates::sent_day, module)?)?;
    module.add_function(wrap_pyfunction!(dates::normalize_dates, module)?)?;
    #[cfg(windows)]
    {
        module.add_function(wrap_pyfunction!(model_http::model_http, module)?)?;
        module.add_class::<ble::BleTransport>()?;
        module.add_class::<shell::DesktopShell>()?;
        module.add_function(wrap_pyfunction!(credentials::dpapi, module)?)?;
        module.add_class::<pet::Mascot>()?;
        module.add_class::<panel::HoverPanel>()?;
        module.add_class::<forms::CalendarForm>()?;
        module.add_class::<settings::SettingsWindow>()?;
        module.add_class::<desktop_loop::DesktopLoop>()?;
        module.add_class::<region::RegionSelector>()?;
        module.add_function(wrap_pyfunction!(mascot::mascot_pixels, module)?)?;
        module.add_function(wrap_pyfunction!(shell::parse_hotkey, module)?)?;
        module.add_function(wrap_pyfunction!(shell::popup_position, module)?)?;
    }
    module.add_function(wrap_pyfunction!(recommend::explore_pool, module)?)?;
    module.add_function(wrap_pyfunction!(recommend::compact_preferences, module)?)?;
    module.add_function(wrap_pyfunction!(recommend::batch_budget, module)?)?;
    module.add_function(wrap_pyfunction!(wechat::news_request, module)?)?;
    module.add_function(wrap_pyfunction!(wechat::news_pages, module)?)?;
    module.add_function(wrap_pyfunction!(ics::export_ics, module)?)?;
    module.add_function(wrap_pyfunction!(agenda::agenda_rows, module)?)?;
    module.add_function(wrap_pyfunction!(agenda::device_snapshot, module)?)?;
    module.add_function(wrap_pyfunction!(news_batches::news_batches, module)?)?;
    module.add_function(wrap_pyfunction!(model_codec::text_payload, module)?)?;
    module.add_function(wrap_pyfunction!(model_codec::chat_reply, module)?)?;
    module.add_class::<database::Database>()?;
    module.add_function(wrap_pyfunction!(database::backup_database, module)?)?;
    module.add("API_VERSION", 10)?;
    Ok(())
}
