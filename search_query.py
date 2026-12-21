"""Bounded Boolean searches. Send only positive text to providers."""
import re
from itertools import product

from net import Problem
from select_books import contains, matches, norm, search_match

ERROR = "Check the search. Try (crime OR mystery) AND punishment NOT collection."
LIMIT = 6
TOKENS = re.compile(r'"[^"]*"|[()]|[^\s()"]+')


def parse(text):
    """Compile OR branches of (value, quoted, excluded) terms. NOT > AND > OR."""
    text = text.translate(str.maketrans("“”", '""')).strip()
    if not text:
        return [[]]
    if text.count('"') % 2:
        raise Problem("Close the quotation marks in your search.")
    tokens = TOKENS.findall(text)
    if len(tokens) > 80 or len(text) > 500:
        raise Problem("Shorten the search to 80 words or fewer.")
    if not any(t.upper() in ("OR", "NOT", "AND") or t.startswith('"') for t in tokens):
        return [[(text, False, False)]]
    # Keep natural titles like And Then There Were None searchable.
    if tokens[0].upper() == "AND" and not any(t.upper() in ("NOT", "OR") for t in tokens):
        return [[(text, False, False)]]
    tokens.reverse()

    def peek():
        return tokens[-1].upper() if tokens else ""

    def expression(level=0):
        if peek() == "NOT":
            tokens.pop()
            left = ("NOT", expression(3))
        elif peek() == "(":
            tokens.pop()
            left = expression()
            if peek() != ")":
                raise Problem(ERROR)
            tokens.pop()
        elif peek() in ("", ")", "AND", "OR"):
            raise Problem(ERROR)
        else:
            word = tokens.pop()
            if not norm(word):
                raise Problem(ERROR)
            left = ("term", word.strip('"'), word.startswith('"'))
        while peek() not in ("", ")"):
            op = "OR" if peek() == "OR" else "AND"
            priority = 1 if op == "OR" else 2
            if priority <= level:
                break
            if peek() in ("OR", "AND"):
                tokens.pop()
            left = (op, left, expression(priority))
        return left

    def clauses(node, exclude=False):
        op = node[0]
        if op == "term":
            return [[(node[1], node[2], exclude)]]
        if op == "NOT":
            return clauses(node[1], not exclude)
        a, b = (clauses(part, exclude) for part in node[1:])
        rows = a + b if (op == "OR") != exclude else [x + y for x, y in product(a, b)]
        if len(rows) > LIMIT:
            raise Problem(f"Use at most {LIMIT} search alternatives.")
        return rows

    tree = expression()
    if tokens:
        raise Problem(ERROR)
    return clauses(tree)


def plans(author, title):
    result = []
    for by, name in product(parse(author), parse(title)):
        terms = tuple(" ".join(s for s, _, excluded in group if not excluded) for group in (by, name))
        if not any(map(norm, terms)):
            raise Problem("Include a positive title or author in every search alternative.")
        result.append((terms, by, name))
    if len(result) > LIMIT:
        raise Problem(f"Use at most {LIMIT} search alternatives.")
    return result


def accepts(book, plan):
    (author, title), by, name = plan
    if not matches(book, author, title):
        return False
    for value, group in ((book.author, by), (book.title, name)):
        for term, quoted, excluded in group:
            if quoted or excluded:
                found = contains(value, term) if quoted else search_match(value, term)
                if found == excluded:
                    return False
    return True
