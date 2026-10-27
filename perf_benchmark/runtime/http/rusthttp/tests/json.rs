use perf_rusthttp::json::string_content_offset;
use serde_json::value::RawValue;

#[test]
fn offsets_require_a_borrowed_string_in_the_original_payload() {
    let payload = br#" "\u1234\\\"" "#;
    let raw: &RawValue = serde_json::from_slice(payload).unwrap();
    assert_eq!(string_content_offset(payload, raw).unwrap(), 2);
    let owned = RawValue::from_string(r#""elsewhere""#.to_owned()).unwrap();
    assert!(string_content_offset(payload, &owned).is_err());
    let number: &RawValue = serde_json::from_str("7").unwrap();
    assert!(string_content_offset(b"7", number).is_err());
}
