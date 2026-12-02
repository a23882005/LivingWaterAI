"""Shared Family routing contract for the fast entry commands."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Route:
    action: str
    commands: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    number: int | None = None
    reply: str | None = None


GREET = Route('greet', ('你好', '您好', '嗨', '哈囉', 'hello', 'hi'),
              reply='❤️ 您好，歡迎使用活水AI\n\n🌿請問要在這個對話登入嗎？')
MENU = Route('menu', ('Menu', '☰ Menu', '選單'))
HELP = Route('help', ('操作小幫手', '💡 操作小幫手', '操作手冊'))
MACRO = Route('macro', ('07', '7'), ('GitHub',), 7,
              'https://www.happihelp.com/v70-engineering/index.html')
HOLDINGS = Route('holdings', ('02', '2'), ('GitHub', 'Drive'), 2)
QUICK_ROUTES = (GREET, MENU, HELP, MACRO, HOLDINGS)
_BY_TEXT = {command.casefold(): route for route in QUICK_ROUTES for command in route.commands}


class TemporaryReadError(Exception):
    """The provider classified this read failure as transient."""


def _read_once_more(provider):
    try:
        return provider()
    except TemporaryReadError:
        return provider()


def select_route(text):
    """Return no new selection for text such as a stock ticker or a reply."""
    command = text.strip().casefold()
    if command in _BY_TEXT:
        return _BY_TEXT[command]
    if re.fullmatch(r'0?[1-9]|1[0-5]', command):
        return Route('original', sources=('GitHub',), number=int(command))
    return None


def run_fast_route(route, *, read_login, verify_login, read_ledger, query_holdings,
                   menu=None, help_text=None):
    """Execute a selected route with the current project's providers.

    The caller binds read_login and read_ledger to its project. verify_login
    uses only that conversation's genuine successful receipt and raises when
    the current registration cannot authorize the request. The same GitHub
    result flows into the original holdings query without a second fetch.
    """
    if route == GREET:
        return GREET.reply
    if route == MENU:
        return menu
    if route == HELP:
        return help_text
    if route not in (MACRO, HOLDINGS):
        raise ValueError('Selection belongs to the original menu')
    registration = _read_once_more(read_login)
    verify_login(registration)
    if route == MACRO:
        return MACRO.reply
    return query_holdings(registration, _read_once_more(read_ledger))


def project_route_table():
    """Render the same fixed table for a hosted project's instructions."""
    lines = []
    for route, purpose in zip(QUICK_ROUTES, ('原問候', '原選單', '原指南', 'V70 工程版', '原持倉查詢'), strict=True):
        steps = ' → '.join(route.sources) if route.sources else '工具 0 次'
        lines.append('／'.join(route.commands) + ' → ' + steps + ' → ' + purpose)
    return '\n'.join(lines)
