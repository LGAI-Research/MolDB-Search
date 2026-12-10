"""The tool layer of configuration (iii): a fork of the agent's tools with the correction
machinery taken out.

It is a fork rather than a switch because the agent (configuration (iv)) runs the very same
code, so turning the correction machinery off where it stands would change the agent too. The
layer is copied instead, and reduced only here. The single-shot and the multi-turn variant
share this one copy, so that they differ in turn budget alone.

Where the line falls -- anything that detects a problem and reacts to it goes; translating a
declared parameter into a query stays.

  removed   the notes / warnings / caveat guidance channel
  removed   the strict AccFG post-check (a reclassification that narrows substructure matches)
  changed   an unrecognised key or property, warned about and then dropped -> hard error
  changed   a qualitative op with no value, handed back to the model -> hard error
  kept      group -> SMARTS resolution, unit conversion (parameters the schema declares)
  kept      filters -> SQL compilation (the body of the tool)

Apart from the reductions recorded in FORK.md this fork is identical to the layer it was
copied from.
"""
