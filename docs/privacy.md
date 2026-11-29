# Privacy and security notes

- Analysis runs in-process with local Presidio and spaCy. No HTTP analyzer,
  external LLM, analytics, or model download is used during runtime.
- Presidio results are reduced immediately to entity type names. Matched text,
  positions, filenames, and paths are never placed in plugin logs, tags, KV
  state, or summaries.
- The plugin stores a random per-index HMAC key and HMAC-SHA256 input
  fingerprints in the scan-index KV table. These are sensitive change-detection
  metadata, not anonymization. The key and digests remain in the index.
- `--dry-run` makes a SQLite online backup into a private mode-0700 temporary
  directory with a mode-0600 database file. It removes the directory after
  closing the adapter. This is not a secure-erasure guarantee for SSDs or
  filesystem journals.
- The source sist2 index already contains extracted text and may contain PII.
  PII tags make that index easier to discover and do not encrypt, redact, or
  restrict it. Protect the index directory and backups with normal host access
  controls and disk encryption as appropriate.
- `pii.*` paths produced by the plugin are reserved for plugin ownership. Do
  not add manual tags in those exact generated paths if they must be preserved.
  Manual tags outside those paths and other namespaces such as `clip.*` are
  retained.
- Run one mutating script at a time per scan index. The plugin lock coordinates
  only this plugin's own processes; it does not coordinate sist2 scans or other
  scripts.
- No tag does not mean a document is free of PII. OCR misses, upstream
  truncation, unsupported languages, recognizer limitations, and false
  positives/negatives are expected. This is not a DLP or compliance scanner.
