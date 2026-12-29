"""Language helpers shared by the index and the router (French and English)."""

import re
import unicodedata

# Function words ignored by lexical matching.
STOP = frozenset(
    {"about", "above", "after", "ainsi", "all", "aller", "allez", "allons", "alors", "also",
     "among", "and", "any", "apres", "are", "aucun", "aucune", "aura", "aurait", "aussi",
     "autour", "autre", "autres", "aux", "avais", "avait", "avant", "avec", "avez", "avoir",
     "avons", "beaucoup", "been", "before", "being", "below", "between", "bien", "both", "but",
     "can", "ceci", "cela", "celle", "celles", "celui", "ces", "cet", "cette", "ceux",
     "chaque", "chez", "cinq", "comme", "comment", "contre", "could", "dans", "deja", "depuis",
     "derriere", "des", "deux", "devant", "devoir", "did", "dix", "does", "doing", "dois",
     "doit", "doivent", "donc", "done", "dont", "during", "each", "elle", "elles", "encore",
     "entre", "est", "etaient", "etait", "ete", "etes", "etre", "eux", "faire", "fais",
     "faisons", "fait", "faites", "falloir", "faut", "few", "five", "font", "for", "four",
     "from", "had", "has", "have", "her", "his", "hors", "how", "huit", "ils", "into", "its",
     "jamais", "just", "juste", "les", "leur", "leurs", "lors", "lui", "mais", "make", "mal",
     "malgre", "may", "meme", "mes", "met", "mettre", "might", "mis", "moi", "mon", "more",
     "most", "must", "neuf", "non", "nos", "not", "notre", "nous", "one", "only", "ont",
     "onto", "other", "oui", "our", "over", "own", "par", "parmi", "pas", "pendant", "peu",
     "peut", "peuvent", "peux", "plus", "plusieurs", "pour", "pourquoi", "pouvoir", "puis",
     "quand", "quatre", "que", "quel", "quelle", "quelles", "quelque", "quelques", "quels",
     "qui", "quoi", "rien", "sais", "sait", "same", "sans", "savoir", "selon", "sept", "sera",
     "serait", "seront", "ses", "seulement", "shall", "should", "six", "soi", "some", "sommes",
     "son", "sont", "sous", "such", "suis", "sur", "tes", "than", "that", "the", "their",
     "them", "then", "these", "they", "this", "those", "three", "through", "toi", "ton", "too",
     "toujours", "tous", "tout", "toute", "toutes", "tres", "trois", "trop", "two", "under",
     "une", "uniquement", "upon", "vais", "vas", "vers", "very", "veulent", "veut", "veux",
     "vont", "vos", "votre", "vouloir", "vous", "was", "were", "what", "when", "where",
     "which", "who", "whom", "whose", "why", "will", "with", "within", "without", "would",
     "you", "your"})

# Common verbs that may support a match but never justify one alone.
WEAK = frozenset(
    {"ajouter", "check", "choisir", "compare", "comparer", "controler", "corriger", "eviter",
     "fiche", "fiches", "identifier", "lose", "perdre", "perdus", "piste", "pistes", "prepare",
     "preparer", "reperer", "resume", "resumer", "retenir", "summarize", "summary", "verifie",
     "verifier"})

# Split a request into intents: conjunctions, separators and sentence ends.
SPLIT = re.compile(
    r"\s+(?:et aussi|ainsi que|puis|et|mais|and also|as well as|then|and|but)\s+|[;,+\n]|[.!?]+\s+",
    re.IGNORECASE,
)


def fold(text):
    """Lowercase and strip accents."""
    return "".join(
        c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c)
    )


def words(text):
    """Content words of ``text``: folded, alphanumeric, length > 2 (or qa/ui/ux), not STOP."""
    folded = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))
    return {
        w
        for w in re.findall(r"[a-z0-9]+", folded)
        if (len(w) > 2 or w in ("qa", "ui", "ux")) and w not in STOP
    }


def stem(word):
    """Light English/French suffix folding for intent matching: timing/times/timed -> tim."""
    for suffix in ("ing", "es", "ed", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def stems(text):
    """Folded stems of the informative words of ``text`` (no stop words, no weak verbs)."""
    return {stem(w) for w in words(text) - WEAK}
