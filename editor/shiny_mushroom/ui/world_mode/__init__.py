"""The world map mode's subjects, one module each.

:class:`~shiny_mushroom.ui.overworld_mode.OverworldMode` is assembled from the
mixins here on the terms the window's are
(:mod:`shiny_mushroom.ui.window`): no subject of it owns private state -- the
document, the selection, the hand and the picture are read and written across
every part of the mode -- so a delegate would need its interface invented
first, and would carry a back-reference in the meantime. A mixin says what the
shape actually is: one object, its methods grouped by subject.

A mixin declares no state of its own. Every attribute it touches is
``OverworldMode``'s, set in ``OverworldMode.__init__``, which stays the one
place the mode's state is declared and described. :mod:`.kinds` holds the
vocabulary they all speak, so a mixin can ask which kind a selection is
without importing the class it is mixed into.
"""
