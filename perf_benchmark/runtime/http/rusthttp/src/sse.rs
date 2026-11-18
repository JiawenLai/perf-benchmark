use crate::DecodeError;

#[derive(Clone, Copy, Default, PartialEq, Eq)]
pub enum FrameLayout {
    #[default]
    SingleData,
    CommentFirst,
    IdFirst,
    Other,
}

#[derive(Default)]
struct FrameLayouts {
    current: Option<FrameLayout>,
    dispatched: FrameLayout,
}
impl FrameLayouts {
    fn line(&mut self, line: &str) {
        let line = line.trim_ascii();
        if line.is_empty() {
            return;
        }
        self.current = Some(match self.current {
            None if line.starts_with(':') => FrameLayout::CommentFirst,
            None if line.starts_with("id:") => FrameLayout::IdFirst,
            None if line.starts_with("data:") => FrameLayout::SingleData,
            Some(first @ (FrameLayout::IdFirst | FrameLayout::CommentFirst)) => first,
            _ => FrameLayout::Other,
        });
    }

    fn dispatch(&mut self, fields: &[String]) {
        let layout = match self.current.take() {
            Some(FrameLayout::SingleData) if fields.first().is_none_or(String::is_empty) => {
                FrameLayout::Other
            }
            current => current.unwrap_or_default(),
        };
        // A non-data group may be omitted from the normal data stream.
        // Preserve this mismatch for the observer on its next delivery.
        if self.dispatched != FrameLayout::Other {
            self.dispatched = layout;
        }
    }
}

// Dispatch only at blank lines, discard partial events at EOF. The limit counts
// field/comment bytes, excluding separators, matching the measurement contract.
#[derive(Default)]
pub struct Framer {
    line: Vec<u8>,
    fields: Vec<String>,
    size: usize,
    after_cr: bool,
    seen_line: bool,
    layouts: Option<FrameLayouts>,
}
impl Framer {
    pub fn with_layouts(track: bool) -> Self {
        Self {
            layouts: track.then(FrameLayouts::default),
            ..Self::default()
        }
    }

    pub fn layout(&self) -> FrameLayout {
        self.layouts
            .as_ref()
            .map_or(FrameLayout::SingleData, |layouts| layouts.dispatched)
    }

    pub fn push(&mut self, byte: u8) -> Result<Option<String>, DecodeError> {
        if self.after_cr {
            self.after_cr = false;
            if byte == b'\n' {
                return Ok(None);
            }
        }
        if byte != b'\n' && byte != b'\r' {
            self.line.push(byte);
            if self.size + self.line.len() > 1024 * 1024 {
                return Err(DecodeError::Protocol);
            }
            return Ok(None);
        }
        self.after_cr = byte == b'\r';
        self.size += self.line.len();
        let line = String::from_utf8_lossy(&self.line);
        if let Some(layouts) = &mut self.layouts {
            if line.is_empty() {
                layouts.dispatch(&self.fields);
            } else {
                layouts.line(&line);
            }
        }
        let line = if self.seen_line {
            &line
        } else {
            line.strip_prefix('\u{feff}').unwrap_or(&line)
        };
        self.seen_line = true;
        let mut event = None;
        if line.is_empty() {
            self.size = 0;
            if !self.fields.is_empty() {
                event = Some(self.fields.join("\n"));
                self.fields.clear();
            }
        } else {
            let (field, value) = line.split_once(':').unwrap_or((line, ""));
            if field == "data" {
                self.fields
                    .push(value.strip_prefix(' ').unwrap_or(value).to_owned());
            }
        }
        self.line.clear();
        Ok(event)
    }
}
