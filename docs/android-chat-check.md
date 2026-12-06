# Android chat check

Set ERGO_ANDROID_PACKAGE to a debug test package and ERGO_ANDROID_BASE to its server origin. Open the chat on an emulator with test messages in two agent histories. Set ERGO_ANDROID_TEST=1 and run python3 -m unittest tests.test_android_chat. The check refuses the public release package. If you set ERGO_PRODUCTION_ORIGIN it also refuses that server.

The default emulator serial is emulator-5554. Set ANDROID_SERIAL to choose another device, ADB to choose an adb executable, and ERGO_ANDROID_OUT to choose the results folder.

The check covers Back navigation, the keyboard, reading older messages while an agent replies, and switching agents in the floating window. It uses synthetic stream frames and reads the test histories.
