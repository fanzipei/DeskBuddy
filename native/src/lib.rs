mod article;
mod headlines;
mod mix;
mod news_queue;
mod notes;
mod recurrence;
mod schedule;
mod storage;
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
    module.add("API_VERSION", 2)?;
    Ok(())
}
