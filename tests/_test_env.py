import atexit
import os
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

_TMP_DATA = tempfile.TemporaryDirectory(prefix="alo_test_data_")
atexit.register(_TMP_DATA.cleanup)

# Đảm bảo test không bao giờ đụng DATA_DIR thật hay DATABASE_URL thật (kể cả khi chạy ở máy local hay CI).
os.environ["DATA_DIR"] = _TMP_DATA.name
os.environ["DATABASE_URL"] = ""
os.environ["POSTGRES_URL"] = ""
os.environ["SUPABASE_DB_URL"] = ""
os.environ["THUEAPIBANK_TOKEN"] = ""
os.environ["JAYTEAM_API_KEY"] = "jt_test_dummy_key"
os.environ["ZALO_BOT_TOKEN"] = "zalo_test_dummy_token"
os.environ["ZALO_WEBHOOK_SECRET"] = "zalo_test_secret_123"

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "0000000000:TEST_BOT_TOKEN_ONLY")
os.environ.setdefault("ADMIN_IDS", "100000001")
os.environ.setdefault("ADMIN_PIN", "123456")
os.environ.setdefault("SECRET_KEY", "sk_test_dummy_key_0001")
os.environ.setdefault("PUBLIC_KEY", "pk_test_dummy_key_0001")
os.environ.setdefault("SUPER_ADMIN_USERNAME", "testsuper")
os.environ.setdefault("SUPER_ADMIN_PASSWORD", "testsuperpass")
