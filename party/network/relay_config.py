# 请将下方 RELAY_URL 替换为你自己在 Cloudflare 控制台绑定的自定义子域名
# 例如: RELAY_URL = "wss://party.yourdomain.com"
# 也可通过环境变量 AAROSE_RELAY_URL 或 ROSE_RELAY_URL 覆盖此默认值
import os

_DEFAULT_RELAY_URL = "wss://rose.aameow.com"
RELAY_URL = os.environ.get("AAROSE_RELAY_URL") or os.environ.get("ROSE_RELAY_URL") or _DEFAULT_RELAY_URL
