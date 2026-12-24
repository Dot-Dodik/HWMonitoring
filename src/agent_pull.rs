//! Bounded decoder for the zlib frame returned by a registered pull agent.
use miniz_oxide::{
    inflate::stream::{inflate, InflateState},
    DataFormat, MZFlush, MZStatus,
};

pub const MAX_FRAME_BYTES: usize = 2 * 1024 * 1024;
const MAX_PAYLOAD_BYTES: usize = 2 * 1024 * 1024;
const ZLIB_V1: [u8; 3] = [0, 0, 1];

#[derive(Debug, PartialEq, Eq)]
pub enum FrameError {
    Oversize,
    Header,
    Zlib,
    Text,
}

pub fn decode_frame(frame: &[u8]) -> Result<String, FrameError> {
    if frame.len() > MAX_FRAME_BYTES {
        return Err(FrameError::Oversize);
    }
    let compressed = frame
        .strip_prefix(&ZLIB_V1)
        .filter(|input| !input.is_empty())
        .ok_or(FrameError::Header)?;
    let mut output = vec![0; MAX_PAYLOAD_BYTES + 1];
    let mut state = InflateState::new_boxed(DataFormat::Zlib);
    let result = inflate(&mut state, compressed, &mut output, MZFlush::Finish);
    if result.bytes_written > MAX_PAYLOAD_BYTES {
        return Err(FrameError::Oversize);
    }
    if result.status != Ok(MZStatus::StreamEnd) || result.bytes_consumed != compressed.len() {
        return Err(FrameError::Zlib);
    }
    output.truncate(result.bytes_written);
    let text = String::from_utf8(output).map_err(|_| FrameError::Text)?;
    if !text.starts_with("<<<check_mk>>>\n") || !text.ends_with('\n') || text.contains('\0') {
        return Err(FrameError::Text);
    }
    Ok(text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use miniz_oxide::deflate::compress_to_vec_zlib;

    fn frame(payload: &[u8]) -> Vec<u8> {
        let mut data = ZLIB_V1.to_vec();
        data.extend(compress_to_vec_zlib(payload, 1));
        data
    }

    #[test]
    fn decodes_only_one_complete_checked_zlib_stream() {
        let text = "<<<check_mk>>>\nHostname: lab\n<<<local:sep(0)>>>\n";
        let valid = frame(text.as_bytes());
        assert_eq!(decode_frame(&valid).unwrap(), text);
        assert_eq!(
            decode_frame(&valid[..valid.len() - 1]),
            Err(FrameError::Zlib)
        );
        let mut trailing = valid.clone();
        trailing.extend_from_slice(&valid[ZLIB_V1.len()..]);
        assert_eq!(decode_frame(&trailing), Err(FrameError::Zlib));
        let mut corrupted = valid.clone();
        *corrupted.last_mut().unwrap() ^= 1;
        assert_eq!(decode_frame(&corrupted), Err(FrameError::Zlib));
        let mut wrong_version = valid;
        wrong_version[2] = 2;
        assert_eq!(decode_frame(&wrong_version), Err(FrameError::Header));
        assert_eq!(
            decode_frame(&frame(b"<<<check_mk>>>\n\xff\n")),
            Err(FrameError::Text)
        );
    }

    #[test]
    fn bounds_compressed_and_decompressed_sizes() {
        let mut payload = b"<<<check_mk>>>\n".to_vec();
        payload.resize(MAX_PAYLOAD_BYTES - 1, b'x');
        payload.push(b'\n');
        assert_eq!(
            decode_frame(&frame(&payload)).unwrap().len(),
            MAX_PAYLOAD_BYTES
        );
        payload.push(b'\n');
        assert_eq!(decode_frame(&frame(&payload)), Err(FrameError::Oversize));
        assert_eq!(
            decode_frame(&vec![0; MAX_FRAME_BYTES + 1]),
            Err(FrameError::Oversize)
        );
    }
}
