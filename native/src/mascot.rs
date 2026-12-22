//! Draw the mascot once per state. Output is premultiplied BGRA for Win32.
use pyo3::{exceptions::PyValueError, prelude::*, types::PyBytes};
use tiny_skia::{
    FillRule, LineCap, LineJoin, Paint, Path, PathBuilder, Pixmap, Rect, Stroke, Transform,
};
const INK: u32 = 0x2c5245;
const CREAM: u32 = 0xfffdf0;
const BLUE: u32 = 0xc6ebff;
struct Canvas {
    pix: Pixmap,
    transform: Transform,
}
fn box_path(x: f32, y: f32, w: f32, h: f32, r: f32) -> Path {
    let mut p = PathBuilder::new();
    let (a, b) = (x + w, y + h);
    let k = 0.448 * r;
    p.move_to(x + r, y);
    p.line_to(a - r, y);
    p.cubic_to(a - k, y, a, y + k, a, y + r);
    p.line_to(a, b - r);
    p.cubic_to(a, b - k, a - k, b, a - r, b);
    p.line_to(x + r, b);
    p.cubic_to(x + k, b, x, b - k, x, b - r);
    p.line_to(x, y + r);
    p.cubic_to(x, y + k, x + k, y, x + r, y);
    p.close();
    p.finish().unwrap()
}
fn oval(x: f32, y: f32, w: f32, h: f32) -> Path {
    PathBuilder::from_oval(Rect::from_xywh(x, y, w, h).unwrap()).unwrap()
}
fn color(rgb: u32, alpha: u8) -> Paint<'static> {
    let mut p = Paint::default();
    p.set_color_rgba8((rgb >> 16) as u8, (rgb >> 8) as u8, rgb as u8, alpha);
    p
}
impl Canvas {
    fn fill(&mut self, path: &Path, rgb: u32) {
        self.pix.fill_path(
            path,
            &color(rgb, 255),
            FillRule::Winding,
            self.transform,
            None,
        )
    }
    fn stroke(&mut self, path: &Path, rgb: u32, width: f32) {
        let pen = Stroke {
            width,
            line_cap: LineCap::Round,
            line_join: LineJoin::Round,
            ..Default::default()
        };
        self.pix
            .stroke_path(path, &color(rgb, 255), &pen, self.transform, None)
    }
    fn line(&mut self, x: f32, y: f32, a: f32, b: f32, rgb: u32, width: f32) {
        let mut p = PathBuilder::new();
        p.move_to(x, y);
        p.line_to(a, b);
        self.stroke(&p.finish().unwrap(), rgb, width)
    }
    // Rounded segments stay legible at the smallest desktop scale.
    fn digit(&mut self, n: u8, x: f32) {
        let mask = [0x3f, 0x06, 0x5b, 0x4f, 0x66, 0x6d, 0x7d, 0x07, 0x7f, 0x6f][n as usize];
        for (i, (a, b, c, d)) in [
            (1., 21., 7., 21.),
            (8., 22., 8., 26.),
            (8., 28., 8., 32.),
            (1., 33., 7., 33.),
            (0., 28., 0., 32.),
            (0., 22., 0., 26.),
            (1., 27., 7., 27.),
        ]
        .into_iter()
        .enumerate()
        {
            if mask & (1 << i) != 0 {
                let left = if n == 1 { x - 3. } else { x };
                self.line(left + a, b, left + c, d, INK, 2.25)
            }
        }
    }
}
pub fn render(scale: f32, day: u8, blink: bool, hover: bool) -> (i32, i32, Vec<u8>) {
    let w = (116. * scale).round() as u32;
    let h = (126. * scale).round() as u32;
    let mut c = Canvas {
        pix: Pixmap::new(w, h).unwrap(),
        transform: Transform::from_row(scale, 0., 0., scale, 3. * scale, 5. * scale),
    };
    c.pix.fill_path(
        &oval(20., 101., 73., 9.),
        &color(0x244131, 22),
        FillRule::Winding,
        c.transform,
        None,
    );
    for (x, y, a, b) in [
        (37., 88., 32., 101.),
        (75., 88., 80., 101.),
        (28., 102., 37., 102.),
        (75., 102., 84., 102.),
    ] {
        c.line(x, y, a, b, INK, 4.);
    }
    let paper = box_path(13., 15., 85., 76., 12.);
    c.fill(&paper, CREAM);
    c.fill(&box_path(13., 15., 85., 23., 11.), 0xf2aa7f);
    c.fill(&box_path(13., 26., 85., 12., 0.), 0xf2aa7f);
    c.stroke(&paper, INK, 2.5);
    c.line(14., 38., 97., 38., INK, 2.5);
    for x in [33., 78.] {
        c.line(x, 9., x, 23., INK, 5.);
    }
    c.digit(day / 10, 45.);
    c.digit(day % 10, 58.);
    for x in [37., 73.] {
        if blink {
            c.line(x - 3., 51., x + 3., 51., INK, 2.7)
        } else {
            c.fill(&oval(x - 2.8, 47., 5.6, 7.8), INK)
        }
    }
    let mut smile = PathBuilder::new();
    smile.move_to(50., 53.);
    smile.cubic_to(52., 58., 59., 58., 61., 53.);
    c.stroke(&smile.finish().unwrap(), INK, 2.7);
    for x in [25., 76.] {
        c.fill(&oval(x, 54., 10., 4.), 0xefc3a4)
    }
    let screen = box_path(6., 61., 99., 33., 7.);
    c.fill(&screen, if hover { 0x29c5ff } else { 0x16aeea });
    c.stroke(&screen, 0x15354e, 2.4);
    c.fill(&box_path(10., 65., 91., 25., 4.), 0x132c46);
    c.fill(&box_path(14., 68., 83., 19., 3.), 0x216bd6);
    for (x, y, a, b) in [
        (25., 75., 59., 75.),
        (25., 81., 48., 81.),
        (78., 78., 82., 81.),
        (82., 81., 88., 74.),
    ] {
        c.line(x, y, a, b, BLUE, 2.3);
    }
    for x in [3., 95.] {
        let hand = oval(x, 65., 13., 12.);
        c.fill(&hand, CREAM);
        c.stroke(&hand, INK, 2.2)
    }
    let mut pixels = c.pix.take();
    for px in pixels.as_chunks_mut::<4>().0 {
        px.swap(0, 2)
    }
    (w as i32, h as i32, pixels)
}
#[pyfunction]
pub fn mascot_pixels(py: Python<'_>, day: u8, scale: f32) -> PyResult<Bound<'_, PyBytes>> {
    if !(1..=31).contains(&day) || !(0.5..=6.).contains(&scale) {
        return Err(PyValueError::new_err("Invalid day or scale"));
    }
    Ok(PyBytes::new(py, &render(scale, day, false, false).2))
}
#[test]
fn renders_all_days() {
    let mut images = std::collections::HashSet::new();
    for day in 1..=31 {
        let (_, _, frame) = render(1., day, false, false);
        assert_eq!(frame.len(), 116 * 126 * 4);
        assert!(frame
            .as_chunks::<4>()
            .0
            .iter()
            .all(|p| p[..3].iter().all(|v| *v <= p[3])));
        assert!(images.insert(frame));
    }
}
