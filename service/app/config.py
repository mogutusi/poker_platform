# 基础设施配置(单一事实源 = service/.env,见 config.md / dev.md「两套配置文件」)。
#
# 与游戏可调参数 app/gameconfig.py(poker.env,另一轨)分开:那是「换房/换策略想调的数」,这是
# 「DATABASE_URL 等基础设施/密钥」。
#
# 服务、CLI 和 Alembic 都通过 app.db.engine.database_url 选择库。仅开发环境允许 SQLite 缺省。

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT = Path(__file__).parent.parent  # service/ 目录;.env 归此(见 dev.md);锚绝对路径,CWD 无关


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",  # .env 里其它/未来键不报错
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    # 进程环境优先于 .env。生产必须明确指定数据库，禁止在配置对象的 repr 中显示连接串。
    DATABASE_URL: str | None = Field(default=None, repr=False)

    # 允许跨源访问的前端来源,逗号分隔。浏览器对 fetch 到别的 origin 会先发预检,
    # 服务器不回 Access-Control-Allow-Origin 就整个请求被拦掉——0079 起前端跑在 3000 端口、
    # 后端在 8000,不配这个连登录都发不出去(Node 里的冒烟不受此约束,所以一直没暴露)。
    # 默认只放行本机前端的两种写法(localhost 与 127.0.0.1 是不同的 origin,要都列)。
    # 生产同源部署(反代到同一域名)时留空即可,那时根本不需要 CORS。
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"


# 导入时读取配置，在选择数据库时按 APP_ENV 校验。
settings = Settings()
