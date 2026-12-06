use framework "AppKit"
use scripting additions

on run
	try
		set choice to button returned of (display dialog ¬
			"Remove Schoolweek from Applications and turn off launch at sign-in for your account? You can also permanently delete your saved Canvas setup, cached assignments, and reset backups." ¬
			with title "Uninstall Schoolweek" buttons {"Cancel", "Keep Canvas data", "Delete Canvas data"} default button "Keep Canvas data" cancel button "Cancel")
		my quitSchoolweek()

		set userHome to POSIX path of (path to home folder from user domain)
		if choice is "Delete Canvas data" then
			-- Ask for administrator consent before deleting the user's saved data.
			do shell script "/usr/bin/true" with administrator privileges
			set cleanupScript to POSIX path of (path to resource "macos-uninstall-data.pl")
			do shell script "/usr/bin/perl " & quoted form of cleanupScript & " " & quoted form of userHome
		end if
		do shell script "/bin/rm -f " & quoted form of (userHome & "Library/LaunchAgents/org.schoolweek.desktop.plist")

		-- The uninstaller is a separate bundle so it can run even if Schoolweek is damaged.
		do shell script "/bin/rm -rf /Applications/Schoolweek.app '/Applications/Uninstall Schoolweek.app' && { /usr/sbin/pkgutil --forget org.schoolweek.desktop >/dev/null 2>&1 || true; }" with administrator privileges
		display dialog "Schoolweek was uninstalled." with title "Uninstall Schoolweek" buttons {"OK"}
	on error errorMessage number errorNumber
		if errorNumber is not -128 then
			display dialog errorMessage with title "Schoolweek uninstall could not finish" buttons {"OK"} with icon stop
		end if
	end try
end run

on quitSchoolweek()
	repeat with bundleID in {"org.schoolweek.desktop", "Schoolweek"}
		my quitCopies(contents of bundleID)
	end repeat
end quitSchoolweek

on quitCopies(bundleID)
	set runningApplication to current application's NSRunningApplication
	set runningCopies to runningApplication's runningApplicationsWithBundleIdentifier:bundleID
	repeat with schoolweekApp in (runningCopies as list)
		schoolweekApp's terminate()
	end repeat
	repeat 100 times
		set runningCopies to runningApplication's runningApplicationsWithBundleIdentifier:bundleID
		if (runningCopies's |count|() as integer) is 0 then return
		delay 0.1
	end repeat
	error "Schoolweek did not quit. Close it from its window or menu bar icon, then retry uninstall."
end quitCopies
