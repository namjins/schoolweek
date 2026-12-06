# Release checklist

Schoolweek is intended to be installed separately by each household, with one locally stored Canvas account token per installation. Phones and Chromebooks connect to that installation; they do not add Canvas accounts. Nothing in this repository publishes or hosts the dashboard for others.

Before making the repository public:

- Verify the personal non-Docker launcher, operating-system permissions, and local-only listening on real Windows, macOS, Linux, and Chromebook devices.
- Install the Windows Setup EXE and macOS PKG on clean devices. Check that existing ZIP users keep their setup, upgrades restore missing program files, reset retains a private backup, sign-in starts minimized without opening a browser, and quitting stops the dashboard.
- Verify both uninstallers quit Schoolweek when the window is open or minimized, remove the app and its sign-in entry, allow keeping or deleting the current user's Canvas setup, and leave unrelated data alone. On Mac, include the previous ZIP build and confirm that **Delete Canvas data** stops when the terminal launcher is still running. After closing the terminal launcher, retry and check that the data and reset backups are removed.
- Verify the offline demo by opening `static/index.html` directly in representative browsers; local-file browser automation is restricted in this environment.
- Verify the student-account path using an actual student account, including schools that restrict the observees endpoint, grading periods, and included assignment details. Synthetic tests do not establish real-school compatibility.
- Test a clean setup, PIN creation, restart, token expiry, guided personal token replacement and recovery, local network access, and permissions on macOS, Windows, and Linux. Windows has not been verified on a real Windows system. Linux guided setup has been exercised in a container but not on a clean Linux machine; the personal Python mode and ChromeOS also need device testing.
- Review the entire Git history, sample files, scripts, logs, and release artifacts for personal information and credentials. Never include the actual token, encrypted cache, `.env`, real school address, student details, or local network settings.
- Confirm with Instructure and the school how the [Canvas OAuth policy](https://developerdocs.instructure.com/services/canvas/oauth2/file.oauth) applies to separately self-hosted copies. Its documentation says applications used by multiple users must use OAuth and does not clearly state whether separate single-account installations are an exception. This version implements only the personal-token flow.
- Check that users understand the dashboard is readable by anyone who can reach it, the PIN protects only hide/unhide, and traffic on the local network uses HTTP.
- Verify the README and guided setup with students and parents who have not used a terminal or the project before, and with a technical user. The documentation has been reviewed from these perspectives, but those reviews do not replace usability tests with real people. Document any remaining restrictions honestly.
