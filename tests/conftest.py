import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="postero-")
os.environ["DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["IMPORT_DIR"] = os.path.join(_tmp, "import")
os.environ.pop("APP_PASSWORD", None)
