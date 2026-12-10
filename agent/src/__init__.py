"""Source package for the agent.

Sub-packages by role:
  - domain : deterministic domain infrastructure (db, units, properties, structure,
             naming, search)
  - tools  : the tool surface exposed to the model (a registry plus the individual tools)
  - agent  : the tool-use multi-turn loop (model, prompt, parsing, chat), together with
             self-correction, answer grounding and clarification

Example:
    from src import agent, tools
    pipe = agent.load_model(...)
    chat = agent.Chat(pipe)
    chat.send("...")
"""
