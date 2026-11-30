import re
import version


def test_app_version_uses_build_number_and_iso_date():
    assert re.match(r"^Build \d+ · \d{4}-\d{2}-\d{2}$", version.APP_VERSION)
