"""The initialized workspace for this web, worker or single-user process.

Request identity and the current job lease are scoped by their respective owners.
"""
store = None
