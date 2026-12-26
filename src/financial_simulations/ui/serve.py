"""What ``financial-simulations ui`` gives Streamlit to run.

Streamlit reads this file again after a page reload, and nothing else: with its file watcher off, the app's own modules
are read once, when the server starts. The app's files can then be updated while it is open. The open session keeps
working on the code it started with, and a restart brings in the new code. When Streamlit reloaded the modules under an
open session, the results and histories the session held belonged to the old modules' classes: running the plan again and
saving results both failed.
"""

from financial_simulations.ui.app import main

main()
