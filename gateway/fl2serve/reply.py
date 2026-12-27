"""Splits a reply into hidden and public tokens while it arrives, and frames the public ones (PROTOCOL.md sections 1, 8)."""

import codecs


class Reply:
    def __init__(self, model, exact=True):
        """exact: for clients that read fp.b. The others get U+FFFD for bytes that are no UTF-8, and no exact framing."""
        self.pieces, self.opens = model.pieces, model.opens
        self.ends = frozenset(model.forbidden_think)
        self.tokens, self.hiding, self.fresh = [], model.thinking, not model.thinking
        self.think = [0, 0]  # the hidden tokens are tokens[start:stop]
        self.exact, self.framed = exact, True
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.dead = b""  # from the first byte that can never be sent as text

    def feed(self, tokens):
        """The public ones among the reply's next tokens."""
        ahead = ()
        if self.fresh and tokens:  # Only a first token can open the reasoning.
            self.fresh = False
            if tokens[0] == self.opens:
                self.hiding, self.tokens, self.think = True, [tokens[0]], [1, 1]
                ahead, tokens = tokens[:1], tokens[1:]
        start = len(self.tokens)
        self.tokens += tokens
        if not self.hiding:
            return tokens
        for i, token in enumerate(tokens):
            if token in self.ends:
                self.hiding, self.think[1] = False, start + i
                return [*ahead, *tokens[i:]]
        self.think[1] = len(self.tokens)
        return ahead

    def frame(self, tokens):
        """The text that public tokens complete, and their entries of fp.b."""
        raw, entries, pieces = b"", [], self.pieces
        for token in tokens:
            piece = pieces[token]
            if piece is None:
                entries.append(~token)  # -(token + 1)
            else:
                entries.append(len(piece))
                raw += piece
        return self.decode(raw), entries

    def decode(self, raw):
        if self.dead:
            self.dead += raw
            return ""
        try:
            return self.decoder.decode(raw)
        except UnicodeDecodeError as why:
            if self.exact:
                self.dead = why.object[why.start :]
                return why.object[: why.start].decode()
            self.framed, self.decoder = False, codecs.getincrementaldecoder("utf-8")("replace")
            return self.decoder.decode(why.object)

    def rest(self):
        """What is left at the end: text for a client that takes U+FFFD, and bytes for one that reads frames."""
        left = self.dead or self.decoder.getstate()[0]
        if left and not self.exact:
            self.framed = False
            return left.decode("utf-8", "replace"), b""
        return "", left

    def spans(self):
        """(ahead, hidden, visible) tokens."""
        start, stop = self.think
        if start == stop:
            return self.tokens, [], []
        return self.tokens[:start], self.tokens[start:stop], self.tokens[stop:]
