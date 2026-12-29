"""媒体阈值由 GameConfig 与其余游戏参数一起加载。文件容量由环境设定，不能超出数据库结构。"""

from pydantic import BaseModel, Field, model_validator


# 与 7cd4e20c351a 迁移中的数据库绝对上限一致。业务限额见 poker.env。
MEDIA_STORAGE_CEILING = 1 << 20


class MediaConfig(BaseModel):
    HTTP_BODY_TIMEOUT_SECONDS: float = Field(ge=1, le=120)
    HTTP_BODY_HEADER_BYTES: int = Field(ge=256, le=65536)
    MEDIA_MAX_UPLOAD_BYTES: int = Field(ge=1024, le=MEDIA_STORAGE_CEILING)
    MEDIA_MAX_OUTPUT_BYTES: int = Field(ge=1024, le=MEDIA_STORAGE_CEILING)
    MEDIA_MAX_READ_BYTES: int = Field(ge=1024, le=MEDIA_STORAGE_CEILING)
    MEDIA_STATIC_BYTES: int = Field(ge=1024, le=MEDIA_STORAGE_CEILING)
    MEDIA_MAX_SIDE: int = Field(ge=32, le=4096)
    MEDIA_AVATAR_SIDE: int = Field(ge=32, le=1024)
    MEDIA_EMOTE_SIDE: int = Field(ge=32, le=1024)
    MEDIA_MAX_FRAMES: int = Field(ge=1, le=512)
    MEDIA_MAX_DURATION_MS: int = Field(ge=100, le=60000)
    MEDIA_MIN_FRAME_MS: int = Field(ge=10, le=1000)
    MEDIA_MAX_TOTAL_PIXELS: int = Field(ge=1024, le=32 * 1024 * 1024)
    MEDIA_PNG_TEXT_BYTES: int = Field(ge=1024, le=MEDIA_STORAGE_CEILING)
    MEDIA_WEBP_QUALITY_STEPS: tuple[int, ...] = Field(min_length=1, max_length=6)
    MEDIA_WEBP_SCALE_STEP: float = Field(ge=0.5, lt=1)
    MEDIA_WEBP_METHOD: int = Field(ge=0, le=6)
    MEDIA_DECODE_MEMORY_MIB: int = Field(ge=128, le=1024)
    MEDIA_DECODE_CPU_SECONDS: int = Field(ge=1, le=15)
    MEDIA_DECODE_TIMEOUT_SECONDS: float = Field(ge=1, le=30)

    MEDIA_MAX_AVATARS: int = Field(ge=1, le=1000)
    MEDIA_MAX_EMOTES: int = Field(ge=1, le=4096)
    MEDIA_EMOTES_PER_USER: int = Field(ge=1, le=4096)
    MEDIA_MAX_FAVORITES: int = Field(ge=1, le=4096)

    MEDIA_BUCKET_USERS: int = Field(ge=1, le=8192)
    MEDIA_UPLOAD_PARALLEL: int = Field(ge=1, le=4)
    MEDIA_UPLOAD_CAPACITY: int = Field(ge=1, le=32)
    MEDIA_UPLOAD_BURST: int = Field(ge=1, le=512)
    MEDIA_UPLOAD_PER_SECOND: float = Field(gt=0, le=20)
    MEDIA_WRITE_CAPACITY: int = Field(ge=1, le=128)
    MEDIA_WRITE_BURST: int = Field(ge=1, le=512)
    MEDIA_WRITE_PER_SECOND: float = Field(gt=0, le=100)
    MEDIA_READ_PARALLEL: int = Field(ge=1, le=32)
    MEDIA_READ_CAPACITY: int = Field(ge=1, le=256)
    MEDIA_READ_BURST: int = Field(ge=1, le=512)
    MEDIA_READ_PER_SECOND: float = Field(gt=0, le=100)
    MEDIA_SEAL_PARALLEL: int = Field(ge=1, le=8)

    MEDIA_MAX_SOURCE_BYTES: int = Field(ge=1024, le=64 * 1024 * 1024)
    MEDIA_MAX_SOURCE_SIDE: int = Field(ge=32, le=16384)
    MEDIA_MAX_SOURCE_PIXELS: int = Field(ge=1024, le=64 * 1024 * 1024)
    MEDIA_REFRESH_SECONDS: int = Field(ge=5, le=3600)
    MEDIA_CACHE_ENTRIES: int = Field(ge=1, le=512)
    MEDIA_FETCH_PARALLEL: int = Field(ge=1, le=16)
    MEDIA_PAGE_SIZE: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def media_constraints(self):
        if self.MEDIA_STATIC_BYTES > min(self.MEDIA_MAX_UPLOAD_BYTES, self.MEDIA_MAX_OUTPUT_BYTES):
            raise ValueError("MEDIA_STATIC_BYTES exceeds media upload or output budget")
        if self.MEDIA_MAX_OUTPUT_BYTES > self.MEDIA_MAX_READ_BYTES:
            raise ValueError("MEDIA_MAX_OUTPUT_BYTES exceeds media read budget")
        if max(self.MEDIA_AVATAR_SIDE, self.MEDIA_EMOTE_SIDE) > self.MEDIA_MAX_SIDE:
            raise ValueError("MEDIA_MAX_SIDE must cover avatar and emote dimensions")
        if self.MEDIA_MIN_FRAME_MS > self.MEDIA_MAX_DURATION_MS:
            raise ValueError("MEDIA_MIN_FRAME_MS exceeds animation duration")
        if self.MEDIA_MAX_SOURCE_BYTES < self.MEDIA_MAX_UPLOAD_BYTES:
            raise ValueError("MEDIA_MAX_SOURCE_BYTES must cover MEDIA_MAX_UPLOAD_BYTES")
        if self.MEDIA_UPLOAD_PARALLEL > self.MEDIA_UPLOAD_CAPACITY or self.MEDIA_READ_PARALLEL > self.MEDIA_READ_CAPACITY:
            raise ValueError("media parallelism exceeds queue capacity")
        if self.MEDIA_DECODE_TIMEOUT_SECONDS < self.MEDIA_DECODE_CPU_SECONDS:
            raise ValueError("media wall time budget is shorter than CPU budget")
        if self.MEDIA_EMOTES_PER_USER > self.MEDIA_MAX_EMOTES:
            raise ValueError("MEDIA_EMOTES_PER_USER exceeds library capacity")
        if any(not 1 <= n <= 100 for n in self.MEDIA_WEBP_QUALITY_STEPS):
            raise ValueError("MEDIA_WEBP_QUALITY_STEPS must contain quality values from 1 to 100")
        return self

    @property
    def media_upload_frame_bytes(self) -> int:
        # Base64 后另留协议字段、序号和密文封包的空间。外层 hex 和 JSON 由 BodyLimit 计量。
        return (self.MEDIA_MAX_UPLOAD_BYTES + 2) // 3 * 4 + self.HTTP_BODY_HEADER_BYTES

    @property
    def media_library_bytes(self) -> int:
        # 每个昵称最多 50 个非 BMP 字符，JSON 转义每个占 12 字节。逐项上取整含标点和字段名。
        return (self.MEDIA_MAX_AVATARS * (50 * 12 + 64) + self.MEDIA_MAX_EMOTES * 56
                + self.MEDIA_MAX_FAVORITES * 32 + 2048)

    def client_media_limits(self) -> dict[str, int | float | list[int]]:
        keys = (
            "max_upload_bytes", "max_output_bytes", "max_read_bytes", "static_bytes", "max_side",
            "max_frames", "max_duration_ms", "min_frame_ms", "max_total_pixels", "avatar_side", "emote_side",
            "max_favorites", "max_emotes", "max_avatars", "max_source_bytes", "max_source_pixels",
            "max_source_side", "refresh_seconds", "cache_entries", "fetch_parallel", "page_size",
        )
        return {
            **{key: getattr(self, "MEDIA_" + key.upper()) for key in keys},
            "webp_quality_steps": list(self.MEDIA_WEBP_QUALITY_STEPS),
            "webp_scale_step": self.MEDIA_WEBP_SCALE_STEP,
        }

    def media_codec_settings(self) -> dict:
        keys = (
            "max_upload_bytes", "max_output_bytes", "static_bytes", "max_side", "max_frames",
            "max_duration_ms", "min_frame_ms", "max_total_pixels", "avatar_side", "emote_side",
            "png_text_bytes", "webp_quality_steps", "webp_scale_step", "webp_method", "decode_memory_mib",
            "decode_cpu_seconds",
        )
        return {key: getattr(self, "MEDIA_" + key.upper()) for key in keys}
