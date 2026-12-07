// Dispatch only at blank lines and discard partial events at EOF.
#[derive(Default)]
pub struct Framer {
    line: Vec<u8>,
    fields: Vec<String>,
    after_cr: bool,
    seen_line: bool,
}
impl Framer {
    pub fn push(&mut self, byte: u8) -> Option<String> {
        if self.after_cr {
            self.after_cr = false;
            if byte == b'\n' {
                return None;
            }
        }
        if byte != b'\n' && byte != b'\r' {
            self.line.push(byte);
            return None;
        }
        self.after_cr = byte == b'\r';
        let line = String::from_utf8_lossy(&self.line);
        let line = if self.seen_line {
            &line
        } else {
            line.strip_prefix('\u{feff}').unwrap_or(&line)
        };
        self.seen_line = true;
        let mut event = None;
        if line.is_empty() {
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
        event
    }
}
