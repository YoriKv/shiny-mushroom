"""The app-wide light/dark appearance, in one palette applied in one place.

The editor themes through **QPalette**, not a stylesheet. Every widget already
draws from palette roles -- the toolbars' marks are stamped with the theme's
ink, the tables wash their selection out of Highlight, the memory map derives
its flat ground from the surface -- so handing the application a different
palette re-colors the whole UI without a per-widget rule anywhere. The only
literals left are the ones that are deliberately *not* theme colors - the
canvas backing and its grid - which have to read the same against the artwork
whichever theme is on.

**Both themes run on Fusion.** The native Windows and macOS styles paint many
controls from platform colors and ignore the application palette, so a dark
palette under them comes out half-light; Fusion honours the palette everywhere
and ships on every platform Qt does. Using it for light as well is what makes a
screenshot from one machine describe the app on the others -- and what lets a
theme be a *palette* here rather than a palette plus a note about which platform
it looks right on. ``setColorScheme`` is requested alongside for the parts a
palette cannot reach - most visibly the Windows title bar - and is a no-op where
the platform cannot honour it, which is exactly why the palettes below are built
here rather than left to Qt's own dark scheme.

**A theme is a data row** (:class:`_PaletteSpec`, tabulated in
:data:`_PALETTES`): a surface color to derive the whole palette from, plus the
handful of roles whose derived value is wrong. ``QPalette(QColor)`` computes
window, button, text and the Light/Mid/Dark/Shadow bevel shades from that one
color, so a theme is a seed to turn rather than forty constants to keep
consistent - and adding one is a row here, not a code path. Light is the
exception in the other direction: it names no surface, because Fusion's own
``standardPalette()`` is already a tuned light palette and there is nothing to
improve on by re-deriving it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QProxyStyle,
    QStyle,
    QStyleFactory,
    QWidget,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# App-wide and remembered across launches: the theme is a property of the person
# using the editor, not of what they have open.
THEME_KEY = "view/theme"


class Theme(Enum):
    """The app's appearance. ``value`` is the stable string persisted in app
    settings under :data:`THEME_KEY`."""

    LIGHT = "light"
    DARK = "dark"


@dataclass(frozen=True)
class _PaletteSpec:
    """One theme's palette as data.

    ``surface`` is the color the whole palette is derived from - the ground
    behind everything that is not an input - or ``None`` to start from the
    style's own ``standardPalette()``. ``roles`` and ``disabled`` then override
    what derivation gets wrong, the latter in the Disabled color group.
    """

    surface: QColor | None = None
    roles: Mapping[QPalette.ColorRole, QColor] = field(default_factory=dict)
    disabled: Mapping[QPalette.ColorRole, QColor] = field(default_factory=dict)


# The dark theme's seed: the surface behind everything that is not an input.
# Dark enough that the canvas is the brightest thing in the window, light enough
# that the bevel shades Qt derives from it still separate a raised control from
# its background.
_DARK_SURFACE = QColor(0x35, 0x35, 0x35)

# What Qt's derivation gets wrong for a dark UI, and nothing more. Its
# derivation assumes the seed is a *button* color on a light desktop, so:
#
# - Base/AlternateBase: derived pure black, which reads as a hole punched in the
#   window. A shade *under* the surface keeps the same figure/ground relation the
#   light theme has, without the contrast jump. The alternate is a step *up*
#   rather than a hair off the base: it is what separates one table row from the
#   next now that the tables band instead of ruling a grid
#   (:mod:`shiny_mushroom.ui.tables`), and a difference of five values is not a
#   separation on a dark surface.
# - Highlight: the derived navy is nearly the surface color, so a selected row
#   would barely show.
# - ToolTip*: Qt keeps the light desktop's pale yellow, the one surface that
#   would still flash white.
# - PlaceholderText: derived as full-strength Text, which makes a hint look like
#   a value.
# - Link: the default blue is too dark to read on the surface.
_DARK_ROLES = {
    QPalette.ColorRole.Base: QColor(0x2B, 0x2B, 0x2B),
    QPalette.ColorRole.AlternateBase: QColor(0x34, 0x34, 0x34),
    QPalette.ColorRole.Highlight: QColor(0x2A, 0x6E, 0xB8),
    QPalette.ColorRole.HighlightedText: QColor(Qt.GlobalColor.white),
    QPalette.ColorRole.ToolTipBase: QColor(0x3C, 0x3C, 0x3C),
    QPalette.ColorRole.ToolTipText: QColor(0xE6, 0xE6, 0xE6),
    QPalette.ColorRole.PlaceholderText: QColor(0xFF, 0xFF, 0xFF, 0x66),
    QPalette.ColorRole.Link: QColor(0x54, 0xA6, 0xFF),
}

# Disabled ink. Qt derives this by *darkening* the text color, which on a dark
# surface lands a shade off black - a disabled label would be less readable than
# no label at all. Grayed toward the surface instead, the direction that reads as
# "off" on a dark UI.
_DARK_DISABLED_TEXT = QColor(0x7A, 0x7A, 0x7A)
_DARK_DISABLED = {
    QPalette.ColorRole.WindowText: _DARK_DISABLED_TEXT,
    QPalette.ColorRole.Text: _DARK_DISABLED_TEXT,
    QPalette.ColorRole.ButtonText: _DARK_DISABLED_TEXT,
    QPalette.ColorRole.HighlightedText: _DARK_DISABLED_TEXT,
    QPalette.ColorRole.Highlight: QColor(0x45, 0x45, 0x45),
}

_PALETTES: dict[Theme, _PaletteSpec] = {
    Theme.LIGHT: _PaletteSpec(),
    Theme.DARK: _PaletteSpec(
        surface=_DARK_SURFACE, roles=_DARK_ROLES, disabled=_DARK_DISABLED
    ),
}


class _UnderlinedMnemonics(QProxyStyle):
    """Show every menu's mnemonic underline without holding Alt down.

    Windows (and any desktop whose theme asks for it) hides the underlines until
    Alt is pressed - the platform's "underline access keys" setting - so a menu
    looks as though it has no keyboard route at all until you already know to
    reach for one. Everything else is delegated: this changes no other part of
    the style it wraps.
    """

    def styleHint(  # noqa: N802 - Qt override
        self,
        hint: QStyle.StyleHint,
        option=None,  # noqa: ANN001 - QStyleOption
        widget=None,  # noqa: ANN001 - QWidget
        returnData=None,  # noqa: ANN001, N803 - QStyleHintReturn
    ) -> int:
        if hint == QStyle.StyleHint.SH_UnderlineShortcut:
            return 1
        return super().styleHint(hint, option, widget, returnData)


def blended(over: QColor, under: QColor, amount: float) -> QColor:
    """``over`` mixed ``amount`` of the way onto ``under``, opaque.

    The one arithmetic behind every colour in the editor that is *derived from
    the palette* rather than written down: a washed table selection, a greyed
    note, the memory map's flat ground, an ARAM run the engine merely keeps.
    Each of those has to hold up on both the light surface and the dark one, and
    a literal that reads right against one is a smear against the other -- so
    they are all stated as a distance from a palette role, and computed here.

    Opaque rather than an alpha brush: an item view's selection is painted by
    the style, and not every style composites a translucent ``Highlight`` the
    same way -- while every one of them fills with a solid colour identically.
    """
    return QColor(
        *(
            round(below + (above - below) * amount)
            for above, below in (
                (over.red(), under.red()),
                (over.green(), under.green()),
                (over.blue(), under.blue()),
            )
        )
    )


#: The events a widget hears a theme switch through. All three, because which
#: of them arrives is not something to depend on: a switch changes the style as
#: well as the palette (see :func:`apply_theme`), and which roles a widget
#: resolves for itself decides what Qt bothers to tell it.
_THEME_CHANGED = (
    QEvent.Type.ApplicationPaletteChange,
    QEvent.Type.PaletteChange,
    QEvent.Type.StyleChange,
)


class _ThemeFollower(QObject):
    """Calls back when its widget hears the theme change -- see
    :func:`follow_theme`."""

    def __init__(
        self, widget: QWidget, callback: Callable[[], object], scale: bool
    ) -> None:
        super().__init__(widget)
        self._callback = callback
        self._events = (
            (*_THEME_CHANGED, QEvent.Type.DevicePixelRatioChange)
            if scale
            else _THEME_CHANGED
        )
        self._calling = False
        widget.installEventFilter(self)

    def eventFilter(  # noqa: N802 - Qt override
        self, watched: QObject, event: QEvent
    ) -> bool:
        if event.type() in self._events and not self._calling:
            self._calling = True
            try:
                self._callback()
            finally:
                self._calling = False
        return False


def follow_theme(
    widget: QWidget, callback: Callable[[], object], *, scale: bool = False
) -> None:
    """Call ``callback`` whenever ``widget`` hears the theme change: the one
    way a widget re-derives what Qt cannot recolour by itself -- a mark baked
    into a pixmap, a palette role set by hand, a colour mixed at paint time.

    ``scale`` adds a change of the screen's device pixel ratio, the other
    thing baked into a pixmap, which Qt delivers as an event of its own.

    Guarded against itself: setting a widget's palette sends it a
    ``PaletteChange`` synchronously, which is one of the events this listens
    for, so a callback that does would otherwise re-enter until the stack ran
    out.
    """
    _ThemeFollower(widget, callback, scale)


def palette_for(theme: Theme, style: QStyle | None = None) -> QPalette:
    """``theme``'s palette, as ``style`` would wear it.

    A theme that names its own surface derives the whole palette from it and
    needs no style at all -- which is what lets a headless caller ask for one.
    A theme that names none *is* the style's standard palette, so it has to be
    handed the style **about to be installed** rather than the outgoing one, and
    says so rather than quietly answering in the wrong style's colours.
    """
    spec = _PALETTES[theme]
    if spec.surface is None:
        if style is None:
            raise ValueError(
                f"the {theme.value} theme is a style's own palette: pass the "
                f"style it is about to be installed on"
            )
        palette = style.standardPalette()
    else:
        palette = QPalette(spec.surface)
    for role, color in spec.roles.items():
        palette.setColor(role, color)
    for role, color in spec.disabled.items():
        palette.setColor(QPalette.ColorGroup.Disabled, role, color)
    return palette


def apply_theme(theme: Theme) -> None:
    """Put ``theme`` on the running application, live.

    A switch changes two things - the style and the palette - and **the palette
    has to be installed first**. Qt propagates an application palette through the
    event loop rather than inside ``setPalette``, and installing a style in
    between re-polishes every widget against the palette it already has: the
    queued PaletteChange is then considered satisfied and never delivered. Any
    widget that bakes a palette color into a pixmap - every toolbar mark in the
    app - listens for exactly that event, so in the other order it would keep
    yesterday's colors until something else invalidated it.
    """
    app = QApplication.instance()
    if app is None:  # nothing to theme yet (import-time, or a headless caller)
        return
    # For the parts of the UI a palette cannot reach. Requested before the
    # palette is read back, since a platform that honours it regenerates the
    # style's standard palette to match.
    app.styleHints().setColorScheme(
        Qt.ColorScheme.Dark if theme is Theme.DARK else Qt.ColorScheme.Light
    )
    style = _UnderlinedMnemonics(QStyleFactory.create("Fusion"))
    app.setPalette(palette_for(theme, style))
    app.setStyle(style)
