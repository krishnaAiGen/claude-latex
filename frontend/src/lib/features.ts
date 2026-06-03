// Frontend feature flags.
//
// SOURCE_CONTROL_ENABLED — push-to-main / version history. Temporarily disabled:
// the feature needs S3 bucket versioning before it can ship, so the UI entry
// points (Source Control + History tabs, the draft "Push" chip, and the push
// modal) are hidden. The matching backend endpoints return 503 (see
// settings.source_control_enabled). Flip back to true once the logic is built.
export const SOURCE_CONTROL_ENABLED = false;
