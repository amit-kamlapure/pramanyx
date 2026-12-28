"""Skip the unrelated provider price refresh on Spend during the offline UI drill."""
import time

from pramanyx.api import app as app
from pramanyx.obs import usage

usage._CATALOGUE_REFRESHED_AT = time.monotonic()
