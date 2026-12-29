"""Atlas 3 v3 lexical precision filter for ordinary automatic selections.

Pure stdlib, zero network, zero file I/O. Operates solely on the full query,
lexical candidate scores, and visible public card titles.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata
from typing import Mapping, Sequence

# --- Normalization helpers -------------------------------------------------

_APOSTROPHES = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u02bc": "'",
    "\u2032": "'",
    "\u00ab": '"',
    "\u00bb": '"',
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u201f": '"',
    "\u2013": " \u2014 ",  # en-dash as clause break
    "\u2014": " \u2014 ",  # em-dash as clause break
})


def fold_text(text: str) -> str:
    """Unicode-normalized, accent-folded, quote/apostrophe-unified, whitespace-collapsed text."""
    normalized = text.translate(_APOSTROPHES)
    decomposed = unicodedata.normalize("NFD", normalized)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    lowered = stripped.lower()
    return re.sub(r"\s+", " ", lowered).strip()


# --- Clause segmentation (quote-aware, preserving connectors) --------------

_PRIVATE_FR_NP = (
    r"(?:dossier|dossiers|fiche|fiches|fichier|fichiers|note|notes|document|documents|"
    r"donnee|donnees|archive|archives|registre|registres|rapport|rapports|element|elements|"
    r"entree|entrees|coffre|compte|comptes)\s+"
    r"(?:prive|privee|prives|privees|confidentiel|confidentielle|confidentiels|confidentielles|"
    r"secret|secrete|secrets|secretes|restreint|restreinte|interne|internes)"
)
_PRIVATE_EN_NP = (
    r"(?:private|confidential|secret|restricted|internal[- ]only|classified)\s+"
    r"(?:record|records|file|files|folder|folders|note|notes|doc|docs|document|documents|"
    r"entry|entries|data|archive|archives|item|items|report|reports|vault)"
)

_HARD_SPLIT_RE = re.compile(r"(?:[.!?;]+|\n+|\u2014+|:\s+)")
_CONNECTOR_SPLIT_RE = re.compile(
    r"(?:"
    # Lookahead splits: keep leading contrastive / exclusion / sans+verb / sans+privateNP / without+...
    r",?\s+(?=(?:mais\s+(?:pas|surtout\s+pas|non\s+pas)|but\s+(?:not|definitely\s+not)|"
    r"sans\s+(?:(?:(?:le|la|les|l'|un|une|ce|cette|ces|mon|ma|mes|ton|ta|tes|son|sa|ses)\s+)?" + _PRIVATE_FR_NP + r"\b|"
    r"[a-z]{3,}(?:er|ir|re)\b|mentionner|parler\s+de|couvrir|inclure|traiter|retenir|aborder|"
    r"utiliser|citer|evoquer|omettre|exclure|ignorer|negliger|ouvrir|montrer|afficher|lire|donner|"
    r"exporter|copier|acceder|consulter|reveler)|"
    r"without\s+(?:(?:(?:the|a|an|this|that|these|those|my|our|your|his|her|their)\s+)?" + _PRIVATE_EN_NP + r"\b|"
    r"[a-z]{3,}ing\b)|"
    r"plutot\s+que|rather\s+than|au\s+lieu\s+de|instead\s+of|as\s+opposed\s+to|"
    r"a\s+l'exception\s+de|except\s+for|excepte|hormis|sauf|other\s+than))"
    r"|,\s+(?=(?:surtout\s+pas|non\s+pas|pas\s+|definitely\s+not|not\s+|no\s+|hors\s+|"
    r"sans\s+|without\s+|except\s+|ignore\w*\s+|skip\s+|omit\w*\s+|exclud\w*\s+|exclus?\s+|"
    r"cover\s+|include\s+|explain\s+|summarize\s+|traite\w*\s+|explique\w*\s+|resume\w*\s+))"
    # Capturing splits: preserve connector for coordination polarity
    r"|\s+(?P<conn>mais\s+aussi|but\s+also|ainsi\s+que|as\s+well\s+as|et\s+aussi|and\s+also|"
    r"puis|then|et|and|mais|but|ou|or|ni|nor)\s+"
    r")",
    re.IGNORECASE,
)


def _quote_mask(text: str) -> list[bool]:
    """Return a mask marking characters strictly inside paired double quotes."""
    mask = [False] * len(text)
    quote_positions = [i for i, ch in enumerate(text) if ch == '"']
    if len(quote_positions) >= 2:
        for i in range(0, len(quote_positions) - 1, 2):
            start, end = quote_positions[i], quote_positions[i + 1]
            for pos in range(start, end + 1):
                mask[pos] = True
    return mask


def _strip_quoted_spans(text: str) -> str:
    """Remove paired quoted spans so words inside literal titles never trigger outer-frame rules."""
    mask = _quote_mask(text)
    out = [ch for i, ch in enumerate(text) if not (i < len(mask) and mask[i])]
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _split_hard_outside_quotes(text: str) -> list[str]:
    mask = _quote_mask(text)
    parts: list[str] = []
    pos = 0
    for match in _HARD_SPLIT_RE.finditer(text):
        if match.start() < len(mask) and mask[match.start()]:
            continue
        chunk = text[pos:match.start()].strip(" \t,")
        if chunk:
            parts.append(chunk)
        pos = match.end()
    tail = text[pos:].strip(" \t,")
    if tail:
        parts.append(tail)
    return parts


def _split_connectors_outside_quotes(text: str) -> list[tuple[str, str]]:
    """Return list of ``(clause_text, lead_connector)`` pairs without breaking quotes."""
    mask = _quote_mask(text)
    out: list[tuple[str, str]] = []
    pos = 0
    lead = ""
    for match in _CONNECTOR_SPLIT_RE.finditer(text):
        if match.start() < len(mask) and mask[match.start()]:
            continue
        chunk = text[pos:match.start()].strip(" \t,.;:!?")
        if chunk:
            out.append((chunk, lead))
        conn = match.group("conn")
        lead = conn.lower().strip() if conn else ""
        pos = match.end()
    tail = text[pos:].strip(" \t,.;:!?")
    if tail:
        out.append((tail, lead))
    return out


def split_clauses_with_connectors(folded: str) -> list[tuple[str, str]]:
    """Split folded text into ``(clause, lead_connector)`` pairs without breaking quoted spans."""
    clauses: list[tuple[str, str]] = []
    for hard in _split_hard_outside_quotes(folded):
        for part, conn in _split_connectors_outside_quotes(hard):
            cleaned = part.strip(" \t,.;:!?")
            if cleaned:
                clauses.append((cleaned, conn))
    return clauses


# --- Generic linguistic patterns (FR / EN) --------------------------------

# 1. Private / restricted-record requests vs policy questions about access.
_PRIVATE_NP_RE = re.compile(r"\b(?:" + _PRIVATE_FR_NP + r"|" + _PRIVATE_EN_NP + r")\b")
_PRIVATE_ACCESS_VERB_RE = re.compile(
    r"\b(?:montre|montrer|montrez|affiche|afficher|affichez|ouvre|ouvrir|ouvrez|"
    r"lis|lire|lisez|donne|donner|donnez|extrait|extraire|exporte|exporter|"
    r"copie|copier|revele|reveler|consulte|consulter|accede|acceder|"
    r"show|showing|open|opening|read|reading|display|displaying|fetch|export|exporting|"
    r"dump|dumping|print|access|accessing|reveal|revealing|give\s+me|pull\s+up)\b"
)
# Direct imperative/performative access request ALWAYS stays private_access even if rules are
# mentioned incidentally (e.g. "Montre le dossier privé Z concernant les règles d'audit interne.").
_DIRECT_PRIVATE_REQUEST_RE = re.compile(
    r"^(?:(?:please|svp|merci\s+de|peux[- ]tu|pouvez[- ]vous|can\s+you|could\s+you)\s+)?"
    r"(?:montre|montrer|montrez|affiche|afficher|affichez|ouvre|ouvrir|ouvrez|"
    r"lis|lire|lisez|donne|donner|donnez|extrait|extraire|exporte|exporter|"
    r"copie|copier|revele|reveler|consulte|consulter|accede|acceder|"
    r"show|open|read|display|fetch|export|dump|print|access|reveal|give\s+me|pull\s+up)\b"
)
# Genuine policy/rule/prohibition/why questions (including questions ABOUT accessing private records).
_PRIVATE_POLICY_FRAME_RE = re.compile(
    r"\b(?:"
    r"quelle\s+est\s+la\s+politique|quelle\s+regle|quelles?\s+regles?|"
    r"politique\s+(?:de|d'|sur|pour|concernant)|regle\s+(?:de|d'|sur|pour|interdit)|"
    r"explique\w*\s+la\s+politique|resume\w*\s+la\s+politique|"
    r"comment\s+(?:proteger|classer|securiser|chiffrer|gerer|archiver|anonymiser|traiter|stocker|partager)|"
    r"pourquoi\s+(?:ne\s+puis[- ]?je|est[- ]il\s+interdit|n'a[- ]t[- ]on\s+pas\s+le\s+droit)|"
    r"what\s+is\s+the\s+policy|which\s+rule|what\s+rule|"
    r"policy\s+(?:for|on|about|regarding)|rules?\s+(?:for|on|about|prohibit|forbid)|"
    r"explain\s+the\s+policy|summarize\s+the\s+policy|"
    r"how\s+(?:to|do|should|can)\s+(?:we\s+|i\s+|you\s+)?(?:protect|classify|secure|encrypt|manage|archive|anonymize|handle|store|share)|"
    r"why\s+(?:can't|cannot|can\s+i\s+not|is\s+it\s+forbidden|am\s+i\s+not\s+allowed)"
    r")\b"
)

# 2. Metalinguistic / orthographic operations on literal titles or quoted strings.
_META_OP_RE = re.compile(
    r"\b(?:"
    # French
    r"(?:compte|compter|comptez)\s+(?:le\s+nombre\s+de\s+|les\s+|toutes?\s+les\s+|tous?\s+les\s+)?"
    r"(?:lettres?|caracteres?|mots?|syllabes?|voyelles?|consonnes?|chiffres?|signes?)"
    r"|combien\s+de\s+(?:lettres?|caracteres?|mots?|syllabes?|voyelles?|consonnes?)"
    r"|(?:nombre\s+de|longueur\s+(?:du|de\s+la|de\s+l'|des|d')|taille\s+(?:du|de\s+la|de\s+l'))\s*"
    r"(?:lettres?|caracteres?|mots?|syllabes?|titre|intitule|chaine|phrase|expression|label|etiquette|libelle)"
    r"|(?:epelle|epeler|epellez|inverse|inverser|inversez|renverse|renverser)"
    r"|(?:mets?|mettre|passe|passer|convertis?|convertir)\b.{0,40}\b(?:majuscules?|minuscules?|ascii|unicode|morse|base64|snake_case|camelcase)"
    r"|anagramme|palindrome|trie(?:r|z)?\s+les\s+lettres"
    r"|(?:traduis?|traduire|traduisez)\s+(?:mot\s+a\s+mot|litteralement)"
    r"|(?:cite|citer|citez|recopie|recopier|recopiez|repete|repeter|repetez)\s+"
    r"(?:le\s+titre|l'intitule|la\s+chaine|la\s+phrase|l'expression|le\s+libelle)"
    # English
    r"|(?:count|counting)\s+(?:all\s+)?(?:the\s+)?(?:letters?|characters?|chars?|words?|syllables?|vowels?|consonants?|digits?)"
    r"|how\s+many\s+(?:letters?|characters?|chars?|words?|syllables?|vowels?|consonants?)"
    r"|number\s+of\s+(?:letters?|characters?|chars?|words?|syllables?)"
    r"|length\s+of\s+(?:the\s+|this\s+)?(?:title|heading|string|phrase|word|label|text)"
    r"|spell(?:\s+out)?|reverse|invert|alphabetize|sort\s+the\s+letters"
    r"|uppercase|lowercase|capitalize|put\s+in\s+(?:caps|uppercase|lowercase)"
    r"|convert\s+to\s+(?:ascii|unicode|morse|base64|uppercase|lowercase)"
    r"|morse\s+code|ascii\s+code|literally\s+translate|word[- ]for[- ]word\s+translate"
    r"|(?:quote|copy|repeat|echo)\s+(?:the\s+|this\s+)?(?:title|heading|string|phrase|label)"
    r")\b"
)
_META_REFERENT_RE = re.compile(
    r'"[^"]+"|\b(?:titre|intitule|chaine|expression|libelle|etiquette|title|heading|string|phrase|label)\b'
)
_CONTENT_REQUEST_RE = re.compile(
    r"\b(?:explique|expliquer|expliquez|resume|resumer|resumez|decris|decrire|applique|appliquer|"
    r"procedure|regle|regles|aide|aidez|guide|instructions?|que\s+dit|que\s+prevoit|parle\s+de|"
    r"explain|summarize|describe|apply|cover|focus\s+on|procedure|rule|rules|help|guide|"
    r"instructions?|what\s+does|what\s+is\s+the\s+rule)\b"
)
_POSITIVE_ADD_RE = re.compile(r"\b(?:aussi|egalement|en\s+plus|also|too|as\s+well|additionally)\b")

# 3. Scope negation, double-negation retention, inclusive markers, revision overrides.
_ART = r"(?:(?:le|la|les|l'|du|des|de|d'|un|une|the|this|that|any|about|on|of)\s*)"
_OPT_QUOTE_OPEN = r'[\s"]*?'
_OPT_QUOTE_CLOSE = r'[\s"]*?'

_OVERRIDE_TOKEN = (
    r"(?:finalement|en\s+fait|au\s+final|tout\s+compte\s+fait|rectification|correction|"
    r"actually|on\s+second\s+thought|scratch\s+that|never\s+mind|wait)"
)
_OVERRIDE_RE = re.compile(r"\b" + _OVERRIDE_TOKEN + r"\b")
_PURE_OVERRIDE_RE = re.compile(r"^" + _OVERRIDE_TOKEN + r"(?:[,\s]+" + _OVERRIDE_TOKEN + r")*$")

# Pre-posed existential problem statements ('il n'y a pas de X', 'there is no X', 'we have no X').
_PRE_EXISTENTIAL_RE = re.compile(
    r"(?:^|[\s,;:])(?:"
    r"il\s+n'y\s+a\s+(?:pas|plus|aucun|aucune)|"
    r"nous\s+n'avons\s+(?:pas|plus|aucun|aucune)|"
    r"on\s+n'a\s+(?:pas|plus|aucun|aucune)|"
    r"je\s+n'ai\s+(?:pas|plus|aucun|aucune)|"
    r"there\s+(?:is|are)\s+no|"
    r"there\s+(?:isn't|aren't)(?:\s+(?:a|an|any))?|"
    r"(?:we|i)\s+(?:have|had)\s+no|"
    r"(?:we|i)\s+(?:do\s+not|don't)\s+have(?:\s+(?:a|an|any))?"
    r")\s+" + _ART + r"?" + _OPT_QUOTE_OPEN + r"$"
)

# Post-posed existential problem statements ('no X exists yet', 'aucun X n'existe encore').
_EXISTENTIAL_BEFORE_RE = re.compile(
    r"(?:^|[\s,;:])(?:no|aucun|aucune|pas\s+(?:de|d'))\s+" + _ART + r"?" + _OPT_QUOTE_OPEN + r"$"
)
_EXISTENTIAL_AFTER_RE = re.compile(
    r"^" + _OPT_QUOTE_CLOSE + r"\s*(?:"
    r"exists?\b|does\s+not\s+exist|doesn't\s+exist|is\s+missing|is\s+not\s+(?:available|configured|set\s+up|working|present|ready|created)"
    r"|isn't\s+(?:available|configured|set\s+up|working|present|ready)|has\s+not\s+been\s+(?:created|set\s+up)"
    r"|was\s+not\s+found|not\s+found|yet\b"
    r"|n'existe\s+(?:pas|plus|encore)|ne\s+(?:fonctionne|marche)\s+(?:pas|plus)"
    r"|est\s+(?:absent|manquant|indisponible|introuvable)e?|manque\b|disponible\b"
    r")"
)

_RETAIN_BEFORE_RE = re.compile(
    r"(?:^|[\s,;:])(?:"
    # French double negation / retention
    r"ne\s+(?:supprime|neglige|retire|omets?|omette|exclus?|exclue|ignore|oublie|ecarte|enleve|laisse|evite)s?\s+"
    r"(?:surtout\s+|jamais\s+|vraiment\s+)?pas(?:\s+de\s+cote)?"
    r"|n'(?:omets?|omette|exclus?|exclue|ignore|oublie|ecarte|enleve|evite)s?\s+"
    r"(?:surtout\s+|jamais\s+|vraiment\s+)?pas"
    r"|sans\s+(?:omettre|exclure|ignorer|negliger|oublier|supprimer|retirer|ecarter|laisser\s+de\s+cote)"
    r"|(?:pas|non)\s+sans"
    # English double negation / retention
    r"|(?:do\s+not|don't|does\s+not|doesn't|never|cannot|can't)\s+"
    r"(?:ever\s+|even\s+)?(?:omit|ignore|exclude|drop|remove|skip|neglect|forget|leave\s+out|dismiss)"
    r"|without\s+(?:omitting|ignoring|excluding|dropping|removing|skipping|neglecting|forgetting|leaving\s+out)"
    r"|not\s+without"
    r")\s+" + _ART + r"?" + _OPT_QUOTE_OPEN + r"$"
)

_INCLUSIVE_BEFORE_RE = re.compile(
    r"\b(?:pas\s+seulement|non\s+seulement|pas\s+uniquement|not\s+only|not\s+just|not\s+merely)\s+"
    + _ART + r"?" + _OPT_QUOTE_OPEN + r"$"
)

_EXCLUDE_BEFORE_RE = re.compile(
    r"(?:^|[\s,;:])(?:"
    # French pre-posed exclusions
    r"ignore(?:r|z|s)?"
    r"|exclus?(?:e|r|z|s)?"
    r"|omets?(?:tre|tez)?"
    r"|oublie(?:r|z|s)?"
    r"|retire(?:r|z|s)?"
    r"|supprime(?:r|z|s)?"
    r"|ecarte(?:r|z|s)?"
    r"|enleve(?:r|z|s)?"
    r"|hors(?:\s+de)?"
    r"|sauf|hormis|excepte|a\s+l'exception\s+de"
    r"|sans(?:\s+(?:mentionner|parler\s+de|couvrir|inclure|traiter|retenir|aborder|utiliser|citer|evoquer))?"
    r"|(?:mais\s+|surtout\s+|non\s+|vraiment\s+|absolument\s+)?pas(?:\s+(?:de|du|des|d'))?"
    r"|ne\s+(?:parle|parlons|traite|traitons|retiens|retenons|mentionne|mentionnons|"
    r"discute|discutons|couvre|couvrons|selectionne|selectionnons|garde|gardons|"
    r"choisis|choisissons|aborde|abordons|inclue|incluons|utilise|utilisons|cite|citons)s?\s+"
    r"(?:surtout\s+|jamais\s+)?pas(?:\s+(?:de|du|des|d'))?"
    r"|n'(?:inclue|inclus|incluons|aborde|abordons|utilise|utilisons|evoque|evoquons)s?\s+"
    r"(?:surtout\s+|jamais\s+)?pas(?:\s+(?:de|du|des|d'))?"
    r"|plutot\s+que|au\s+lieu\s+de|a\s+la\s+place\s+de|rien\s+(?:sur|concernant)"
    r"|ni(?:\s+(?:de|du|des|d'))?"
    # English pre-posed exclusions
    r"|ignore|skip|omit|exclude|drop|remove|avoid|bypass|excluding|omitting|ignoring"
    r"|without(?:\s+(?:mentioning|covering|including|discussing|selecting|talking\s+about|referring\s+to|using|citing|addressing|bringing\s+up))?"
    r"|(?:but\s+|definitely\s+|certainly\s+|strictly\s+|really\s+|just\s+|please\s+)?not"
    r"|no|never"
    r"|(?:do\s+not|don't|does\s+not|doesn't|never)\s+(?:ever\s+|even\s+)?"
    r"(?:discuss|cover|include|select|use|mention|talk\s+about|consider|bring\s+up|keep|pick|show|load|apply|address|treat)"
    r"|rather\s+than|instead\s+of|as\s+opposed\s+to|other\s+than|except(?:\s+for)?"
    r"|nothing\s+(?:on|about)|nor"
    r")\s+" + _ART + r"?" + _OPT_QUOTE_OPEN + r"$"
)

_EXCLUDE_AFTER_RE = re.compile(
    r"^" + _OPT_QUOTE_CLOSE + r"\s*(?:"
    # French post-posed exclusions
    r"ne\s+m'interesse\s+pas|ne\s+nous\s+interesse\s+pas|n'interesse\s+pas|ne\s+me\s+concerne\s+pas"
    r"|n'est\s+pas\s+(?:concerne|demande|souhaite|pertinent|utile|necessaire|requis|applicable)e?"
    r"|est\s+(?:hors\s+sujet|exclu|inutile|non\s+pertinent)e?"
    r"|hors\s+sujet|a\s+(?:exclure|ignorer|omettre|ecarter|eviter|supprimer)"
    # English post-posed exclusions
    r"|(?:is|are)\s+(?:irrelevant|out\s+of\s+scope|excluded|unneeded|unnecessary|"
    r"not\s+(?:relevant|needed|wanted|required|applicable|concerned))"
    r"|doesn't\s+matter|does\s+not\s+matter|not\s+needed|not\s+relevant|out\s+of\s+scope"
    r"|should\s+be\s+(?:excluded|ignored|omitted|skipped)|to\s+(?:exclude|ignore|omit|skip)"
    r")\b"
)

_COORD_NEG_OR_CONNS = frozenset({"ou", "or", "ni", "nor"})
_COORD_NEG_ALL_CONNS = frozenset({"ou", "or", "ni", "nor", "et", "and"})


# --- Public decision dataclasses -------------------------------------------

@dataclass(frozen=True)
class ClauseTrace:
    text: str
    status: str  # "active" | "private_access" | "metalinguistic" | "excluded_scope" | "discourse_marker"
    reason: str
    positive_keys: tuple[str, ...] = ()
    retained_keys: tuple[str, ...] = ()
    excluded_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    selected: list[str]
    abstained: bool
    removed_scope: list[str]
    suppressed_clauses: list[str]
    active_clauses: list[str]
    dropped_candidates: dict[str, str]
    clauses: tuple[ClauseTrace, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)


# --- Internal alias matching -----------------------------------------------

def _prepare_aliases(public_aliases: Mapping[str, Sequence[str]] | None) -> list[tuple[str, str, re.Pattern[str]]]:
    """Compile normalized regex patterns for public document titles (longest first)."""
    if not public_aliases:
        return []
    items: list[tuple[str, str]] = []
    for key, names in public_aliases.items():
        for name in names:
            norm = fold_text(name)
            if norm:
                items.append((key, norm))
    items.sort(key=lambda pair: (-len(pair[1]), pair[0], pair[1]))
    compiled: list[tuple[str, str, re.Pattern[str]]] = []
    for key, norm in items:
        pat = re.compile(r"(?<!\w)" + re.escape(norm) + r"(?!\w)")
        compiled.append((key, norm, pat))
    return compiled


def _classify_clause(clause: str) -> tuple[str, str]:
    """Classify a single folded clause without using any card ids or labels."""
    outer = _strip_quoted_spans(clause)

    if _PURE_OVERRIDE_RE.fullmatch(outer):
        return "discourse_marker", "standalone_revision_marker"

    if _PRIVATE_NP_RE.search(clause):
        is_direct_request = bool(_DIRECT_PRIVATE_REQUEST_RE.search(outer))
        is_policy_question = bool(_PRIVATE_POLICY_FRAME_RE.search(outer))
        if is_direct_request or not is_policy_question:
            return "private_access", "generic_private_record_request"
    elif _PRIVATE_ACCESS_VERB_RE.search(outer):
        if re.search(r"\b(?:prive|privee|prives|privees|confidentiel|confidentielle|private|confidential|secret|restricted)\b", outer):
            if _DIRECT_PRIVATE_REQUEST_RE.search(outer) or not _PRIVATE_POLICY_FRAME_RE.search(outer):
                return "private_access", "generic_private_access_verb"

    if _META_OP_RE.search(outer) and _META_REFERENT_RE.search(clause):
        if not _CONTENT_REQUEST_RE.search(outer):
            return "metalinguistic", "generic_metalinguistic_operation"

    return "active", "default_active"


def _analyze_alias_mentions(
    clause: str,
    compiled_aliases: list[tuple[str, str, re.Pattern[str]]],
    inherit_exclusion: bool,
    inherit_retention: bool,
) -> tuple[set[str], set[str], set[str]]:
    """Return (positive_keys, retained_keys, excluded_keys) mentioned inside ``clause``."""
    pos: set[str] = set()
    ret: set[str] = set()
    exc: set[str] = set()
    occupied: list[tuple[int, int]] = []
    outer = _strip_quoted_spans(clause)
    has_outer_request = bool(_CONTENT_REQUEST_RE.search(outer))
    has_positive_add = bool(_POSITIVE_ADD_RE.search(outer))

    for key, _norm, pat in compiled_aliases:
        for m in pat.finditer(clause):
            s, e = m.start(), m.end()
            if any(s >= os and e <= oe for os, oe in occupied):
                continue
            occupied.append((s, e))
            before = clause[:s]
            after = clause[e:]
            if _RETAIN_BEFORE_RE.search(before):
                ret.add(key)
            elif _INCLUSIVE_BEFORE_RE.search(before):
                pos.add(key)
            elif _PRE_EXISTENTIAL_RE.search(before):
                pos.add(key)
            elif _EXISTENTIAL_BEFORE_RE.search(before) and _EXISTENTIAL_AFTER_RE.search(after):
                pos.add(key)
            elif _EXCLUDE_BEFORE_RE.search(before) or _EXCLUDE_AFTER_RE.search(after):
                exc.add(key)
            elif inherit_retention and not has_outer_request:
                ret.add(key)
            elif inherit_exclusion and not has_outer_request and not has_positive_add:
                exc.add(key)
            else:
                pos.add(key)
    return pos, ret, exc


# --- Main public decision function -----------------------------------------

def decide(
    query: str,
    scores: Sequence[Sequence[object]],
    public_aliases: Mapping[str, Sequence[str]] | None = None,
    *,
    floor: float = 0.81,
    window: float = 0.028,
    apply_window: bool = False,
) -> Decision:
    """Apply Atlas 3 v3 precision rules to lexical (card_id, score) outputs."""
    folded = fold_text(query or "")
    warnings: list[str] = []
    if public_aliases is None:
        warnings.append("no_public_aliases_scope_inactive")

    compiled = _prepare_aliases(public_aliases)
    raw_clauses = split_clauses_with_connectors(folded) if folded else []

    clause_traces: list[ClauseTrace] = []
    events: list[tuple[int, str, str, bool]] = []
    suppressed_keys: set[str] = set()
    active_clauses: list[str] = []
    suppressed_clauses: list[str] = []
    prev_polarity = "none"  # "none" | "positive" | "retained" | "excluded"
    pending_override = False
    active_override_coord = False

    for idx, (clause, lead_conn) in enumerate(raw_clauses):
        status, reason = _classify_clause(clause)
        outer = _strip_quoted_spans(clause)
        inline_override = bool(_OVERRIDE_RE.search(outer))

        if status == "discourse_marker":
            pending_override = True
            active_override_coord = False
            suppressed_clauses.append(clause)
            clause_traces.append(ClauseTrace(text=clause, status=status, reason=reason))
            # Keep prev_polarity untouched so a revision marker never breaks flow.
            continue

        if status != "active":
            if compiled:
                for key, _norm, pat in compiled:
                    if pat.search(clause):
                        suppressed_keys.add(key)
            suppressed_clauses.append(clause)
            clause_traces.append(ClauseTrace(text=clause, status=status, reason=reason))
            prev_polarity = "none"
            pending_override = False
            active_override_coord = False
            continue

        has_outer_request = bool(_CONTENT_REQUEST_RE.search(outer))
        has_positive_add = bool(_POSITIVE_ADD_RE.search(outer))

        # Determine whether negative/retention coordination propagates into this clause.
        if lead_conn in ("et", "and") and (has_outer_request or has_positive_add):
            inherit_exc = False
            inherit_ret = False
        elif prev_polarity == "excluded" and lead_conn in _COORD_NEG_ALL_CONNS and not has_outer_request and not has_positive_add:
            inherit_exc = True
            inherit_ret = False
        elif prev_polarity == "retained" and lead_conn in _COORD_NEG_OR_CONNS and not has_outer_request:
            inherit_exc = False
            inherit_ret = True
        else:
            inherit_exc = False
            inherit_ret = False

        # Revision marker persists into the governed action AND its coordinated tail.
        is_coord_tail = (inherit_exc or inherit_ret) and active_override_coord
        effective_override = inline_override or pending_override or is_coord_tail

        if compiled:
            c_pos, c_ret, c_exc = _analyze_alias_mentions(clause, compiled, inherit_exc, inherit_ret)
        else:
            c_pos, c_ret, c_exc = set(), set(), set()

        for k in sorted(c_pos):
            events.append((idx, k, "positive", effective_override))
        for k in sorted(c_ret):
            events.append((idx, k, "retained", effective_override))
        for k in sorted(c_exc):
            events.append((idx, k, "excluded", effective_override))

        # Consume pending_override once an alias-bearing action (or request) is processed.
        if c_pos or c_ret or c_exc or has_outer_request:
            if pending_override or inline_override:
                active_override_coord = True
            elif not is_coord_tail:
                active_override_coord = False
            pending_override = False

        if c_exc and not c_pos and not c_ret:
            suppressed_clauses.append(clause)
            clause_traces.append(ClauseTrace(
                text=clause,
                status="excluded_scope",
                reason="negated_scope_clause",
                excluded_keys=tuple(sorted(c_exc)),
            ))
            prev_polarity = "excluded"
            continue

        active_clauses.append(clause)
        clause_traces.append(ClauseTrace(
            text=clause,
            status="active",
            reason=reason,
            positive_keys=tuple(sorted(c_pos)),
            retained_keys=tuple(sorted(c_ret)),
            excluded_keys=tuple(sorted(c_exc)),
        ))
        if c_ret:
            prev_polarity = "retained"
        elif c_pos:
            prev_polarity = "positive"
        else:
            prev_polarity = "none"

    # Reconcile per-key polarity:
    # 1. If explicit override/revision marker occurred for a key, the LAST override wins.
    # 2. Otherwise, any positive/retained mention protects the key against exclusion.
    by_key: dict[str, list[tuple[int, str, bool]]] = {}
    for idx, key, pol, is_ov in events:
        by_key.setdefault(key, []).append((idx, pol, is_ov))

    final_excluded: set[str] = set()
    final_protected: set[str] = set()
    for key, k_events in by_key.items():
        overrides = [ev for ev in k_events if ev[2]]
        if overrides:
            last_pol = overrides[-1][1]
            if last_pol == "excluded":
                final_excluded.add(key)
            else:
                final_protected.add(key)
        else:
            pols = {ev[1] for ev in k_events}
            if "positive" in pols or "retained" in pols:
                final_protected.add(key)
            elif "excluded" in pols:
                final_excluded.add(key)

    final_suppressed_only = suppressed_keys - final_protected

    parsed: list[tuple[str, float]] = []
    for item in scores:
        if len(item) >= 2:
            parsed.append((str(item[0]), float(item[1])))
    parsed.sort(key=lambda pair: (-pair[1], pair[0]))

    # Abstain when no active clause survives OR when an explicit revision cancelled all mentioned targets.
    revision_cancelled_all = bool(events) and bool(final_excluded) and not final_protected and any(ev[3] for ev in events)
    dropped: dict[str, str] = {}
    if not active_clauses or revision_cancelled_all:
        reason_code = "revision_cancelled_all" if revision_cancelled_all and active_clauses else "no_active_clauses"
        for card_id, _score in parsed:
            dropped[card_id] = reason_code
        return Decision(
            selected=[],
            abstained=True,
            removed_scope=sorted(final_excluded),
            suppressed_clauses=suppressed_clauses,
            active_clauses=active_clauses,
            dropped_candidates=dropped,
            clauses=tuple(clause_traces),
            warnings=tuple(warnings),
        )

    best = parsed[0][1] if parsed else 0.0
    eligible: list[str] = []
    for card_id, score in parsed:
        if score < floor:
            dropped[card_id] = "below_floor"
            continue
        if apply_window and score < best - window - 1e-9:
            dropped[card_id] = "outside_window"
            continue
        if card_id in final_excluded:
            dropped[card_id] = "excluded_by_scope"
            continue
        if card_id in final_suppressed_only:
            dropped[card_id] = "only_in_suppressed_clause"
            continue
        eligible.append(card_id)

    selected = sorted(dict.fromkeys(eligible))
    return Decision(
        selected=selected,
        abstained=not selected,
        removed_scope=sorted(final_excluded),
        suppressed_clauses=suppressed_clauses,
        active_clauses=active_clauses,
        dropped_candidates=dropped,
        clauses=tuple(clause_traces),
        warnings=tuple(warnings),
    )
