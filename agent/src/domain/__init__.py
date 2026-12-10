"""domain: the deterministic domain infrastructure the harness owns.

Database access and the read-only guard (db), unit conversion (units), the property dictionary
and its statistics (properties), functional-group SMARTS, the structure-query builder and
semantic validation (structure), name -> structure resolution (naming), and the compilation of
a structured spec into safe SQL plus its execution (search).

This layer is neither a tool nor an agent. The tool layer (../tools) calls these functions to
build the surface exposed to the model, and the agent layer (../agent) runs the loop: the model
reasons, the harness executes deterministically.
"""
