"""Keep the browser tests on their own X displays."""

import os

from commandcenter import browsers, config

os.environ.update(PLATFORM_DISPLAY_PERSONAL=":97", PLATFORM_DISPLAY_WORK=":98")
# Discovery may import browsers before it imports this package.
browsers.DISPLAYS = config.desktop_displays()
assert {browsers.display_of("personal"), browsers.display_of("work")}.isdisjoint({":91", ":92"})
