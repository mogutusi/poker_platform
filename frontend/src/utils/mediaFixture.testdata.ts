import type { MediaLimits } from '@/transport/media'

export const limits: MediaLimits = {
  max_upload_bytes: 524288, max_output_bytes: 524288, max_read_bytes: 1048576,
  static_bytes: 40960, max_side: 1024, max_frames: 160, min_frame_ms: 20,
  max_duration_ms: 15000, max_total_pixels: 8388608, max_source_bytes: 8388608,
  max_source_side: 8192, max_source_pixels: 16777216, avatar_side: 160, emote_side: 256,
  max_favorites: 100, max_emotes: 300, max_avatars: 48, refresh_seconds: 30, cache_entries: 48,
  fetch_parallel: 3, page_size: 21, webp_quality_steps: [82, 70, 62, 58], webp_scale_step: 0.8,
}
