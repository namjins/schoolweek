"""Schoolweek's menu bar controls, hosted by the Tk application's Cocoa loop."""

from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory, NSApplicationActivationPolicyRegular,
                    NSImage, NSMenu, NSMenuItem, NSStatusBar, NSVariableStatusItemLength)
from Foundation import NSObject
from objc import IBAction


class SchoolweekMenuTarget(NSObject):
    @IBAction
    def invoke_(self, sender):
        self.actions[sender.tag()]()


def set_menu_bar_mode(background):
    policy = NSApplicationActivationPolicyAccessory if background else NSApplicationActivationPolicyRegular
    NSApplication.sharedApplication().setActivationPolicy_(policy)


def create_menu_bar_item(icon, callbacks):
    bar = NSStatusBar.systemStatusBar()
    item = bar.statusItemWithLength_(NSVariableStatusItemLength)
    image = NSImage.alloc().initWithContentsOfFile_(str(icon))
    if image is None:
        item.button().setTitle_('Schoolweek')
    else:
        image.setSize_((18, 18))
        item.button().setImage_(image)
        item.button().setToolTip_('Schoolweek')

    target = SchoolweekMenuTarget.alloc().init()
    target.actions = callbacks
    menu = NSMenu.alloc().initWithTitle_('Schoolweek')
    for index, title in enumerate(('Show Schoolweek', 'Open dashboard', 'Quit Schoolweek')):
        entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, 'invoke:', '')
        entry.setTarget_(target)
        entry.setTag_(index)
        menu.addItem_(entry)
    item.setMenu_(menu)

    def remove():
        for entry in menu.itemArray():
            entry.setTarget_(None)
        target.actions = ()
        bar.removeStatusItem_(item)

    return remove
