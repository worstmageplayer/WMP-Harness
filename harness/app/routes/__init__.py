from . import chats, compaction, compare, models, pictures, replies, sandbox, server, settings, status, system, workspace

ROUTERS = [
    part.router
    for part in (status, server, models, compare, system, chats, replies, compaction, settings, sandbox, workspace, pictures)
]
