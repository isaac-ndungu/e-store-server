"""Product search: query normalization, synonyms, FTS, and trigram ranking.

PostgreSQL stores a weighted ``search_vector`` column (GIN-indexed) alongside
GIN trigram indexes on product name, SKU, manufacturer model number, short and
long descriptions, brand name, and category name.

Matching is layered so exact identifier hits (SKU, supplier SKU, barcode, GTIN,
manufacturer model number, including separator-stripped compact forms) always
outrank full-text AND matches, which outrank full-text OR / trigram typo
matches. HTML tags are stripped and accents are folded before indexing and
querying so rich-text markup and diacritics never cause false misses.
"""

import html
import re
import unicodedata

from django.contrib.postgres.search import (
    SearchQuery,
    SearchRank,
    SearchVector,
    TrigramSimilarity,
    TrigramWordSimilarity,
)
from django.db import connection
from django.db.models import (
    Case,
    F,
    FloatField,
    IntegerField,
    Q,
    TextField,
    Value,
    When,
)
from django.db.models.functions import Greatest, Lower, Replace

from apps.catalog.models import Brand, Category, Product

# Interchangeable shopper terms, including common Kenyan appliance usage.
# Keep every group a flat tuple of lowercase phrases; phrase entries are
# matched as whole words in the normalized query.
SYNONYM_GROUPS = (
    ("fridge", "refrigerator", "freezer"),
    ("tv", "television", "telly"),
    ("cooker", "stove", "oven"),
    ("microwave", "micro wave", "microwave oven"),
    ("blender", "mixer", "juicer"),
    ("washer", "washing machine"),
    ("stabilizer", "stabiliser", "voltage regulator"),
    ("ac", "aircon", "air conditioner", "air conditioning"),
    ("instant shower", "water heater"),
    ("extension", "socket", "surge protector"),
    ("iron", "pressing iron", "steam iron", "dry iron"),
    ("kettle", "electric kettle", "jug kettle"),
)

# Queries shorter than this cannot produce a useful trigram, so they fall back
# to substring/prefix matching instead of trigram operators.
MIN_TRIGRAM_LENGTH = 3

MAX_QUERY_LENGTH = 200
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WORD_SEPARATOR = re.compile(r"[^a-z0-9]+")
_COMPACT_STRIP = re.compile(r"[^a-z0-9]+")
_UNIT_PATTERN = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(kg|g|l|ltr|litres|liter|ml|w|kw|btu|rpm|inch|in|cm|mm|bar)\b"
)
_COMPACT_UNIT_PATTERN = re.compile(
    r"\b(\d+(?:\.\d+)?)(kg|g|l|ltr|litres|liter|ml|w|kw|btu|rpm|inch|in|cm|mm|bar)\b"
)


def strip_html_tags(raw):
    """Return plain text with HTML tags removed and entities unescaped.

    Args:
        raw (str | None): raw HTML or plain text.

    Returns:
        str: space-collapsed plain text.
    """
    if not raw:
        return ""
    unescaped = html.unescape(str(raw))
    no_tags = _HTML_TAG_RE.sub(" ", unescaped)
    return " ".join(no_tags.split())


def fold_accents(raw):
    """Return ASCII-folded text with diacritics removed.

    Args:
        raw (str | None): input text.

    Returns:
        str: NFKD-decomposed ASCII string.
    """
    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(raw))
    return decomposed.encode("ascii", "ignore").decode("ascii")


def _normalize_energy_grades(text):
    """Preserve energy-rating pluses (``a+++``, ``a++``, ``a+``) as tokens."""
    text = re.sub(r"\ba\+\+\+", " aplus3 ", text)
    text = re.sub(r"\ba\+\+", " aplus2 ", text)
    text = re.sub(r"\ba\+(?![a-z0-9+])", " aplus1 ", text)
    return text


def normalize_search_term(raw):
    """Return a lowercase, punctuation-free, single-spaced search term.

    Args:
        raw (str | None): the raw ``search`` or ``q`` query parameter.

    Returns:
        str: the normalized term, truncated to ``MAX_QUERY_LENGTH``.
    """
    if not raw:
        return ""
    # Preserve inch shorthand (`55"`) as `55 inch` before stripping punctuation.
    prepared = re.sub(r'(\d+)\s*"', r"\1 inch ", str(raw))
    ascii_text = _normalize_energy_grades(fold_accents(prepared).lower())
    words = _WORD_SEPARATOR.sub(" ", ascii_text).split()
    return " ".join(words)[:MAX_QUERY_LENGTH]


def compact_code(raw):
    """Return an alphanumeric-only lowercase string for model/SKU matching.

    Args:
        raw (str | None): SKU, model number, or query string.

    Returns:
        str: separator-free lowercase code.
    """
    if not raw:
        return ""
    return _COMPACT_STRIP.sub("", fold_accents(str(raw)).lower())[:MAX_QUERY_LENGTH]


def normalize_unit_variants(text):
    """Return text variants with number-unit pairs both joined and split.

    Args:
        text (str): normalized lowercase text.

    Returns:
        list[str]: unique variants (original, split, joined).
    """
    if not text:
        return []
    variants = [text]
    split_text = _COMPACT_UNIT_PATTERN.sub(r"\1 \2", text)
    joined_text = _UNIT_PATTERN.sub(r"\1\2", text)
    for candidate in (split_text, joined_text):
        collapsed = " ".join(candidate.split())
        if collapsed and collapsed not in variants:
            variants.append(collapsed)
    return variants


def expand_search_terms(raw):
    """Expand a query with unit variants, compact code forms, and synonyms.

    Args:
        raw (str | None): the raw search term.

    Returns:
        list[str]: sorted unique query variants.
    """
    normalized = normalize_search_term(raw)
    if not normalized:
        return []

    seeds = set(normalize_unit_variants(normalized))
    compact = compact_code(normalized)
    if compact and len(compact) >= 4:
        seeds.add(compact)
    if " " in normalized:
        seeds.add("-".join(normalized.split()))

    variants = set(seeds)
    for seed in seeds:
        for group in SYNONYM_GROUPS:
            for member in group:
                pattern = re.compile(rf"(?<![a-z0-9]){re.escape(member)}(?![a-z0-9])")
                if not pattern.search(seed):
                    continue
                for alternative in group:
                    replaced = " ".join(pattern.sub(alternative, seed).split())
                    if replaced:
                        variants.add(replaced)
    return sorted(variants)


def _flatten_json_text(value):
    """Extract searchable plain text from nested JSON specs/features."""
    if value is None:
        return ""
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            parts.append(str(key).replace("_", " "))
            parts.append(_flatten_json_text(item))
        return " ".join(part for part in parts if part)
    if isinstance(value, (list, tuple)):
        return " ".join(_flatten_json_text(item) for item in value)
    return str(value)


def _indexable_text(raw):
    """Normalize text for FTS indexing: strip HTML, fold accents, expand units."""
    plain = strip_html_tags(raw)
    ascii_text = fold_accents(plain)
    if not ascii_text:
        return ""
    lowered = _normalize_energy_grades(ascii_text.lower())
    split_units = _COMPACT_UNIT_PATTERN.sub(r"\1 \2", lowered)
    joined_units = _UNIT_PATTERN.sub(r"\1\2", lowered)
    if split_units == lowered and joined_units == lowered:
        return lowered
    extras = []
    if split_units != lowered:
        extras.append(split_units)
    if joined_units != lowered:
        extras.append(joined_units)
    return f"{lowered} {' '.join(extras)}"


def _code_variants_text(product):
    """Build space-separated code tokens including separator-free variants."""
    raw_codes = [
        product.sku,
        product.supplier_sku,
        product.manufacturer_model_number,
        product.barcode,
        product.gtin,
    ]
    tokens = []
    for code in raw_codes:
        if not code:
            continue
        tokens.append(fold_accents(code))
        spaced = _WORD_SEPARATOR.sub(" ", fold_accents(code).lower()).strip()
        if spaced and spaced not in tokens:
            tokens.append(spaced)
        compact = compact_code(code)
        if compact and compact not in tokens:
            tokens.append(compact)
    return " ".join(tokens)


def build_product_search_vector(product):
    """Build a weighted PostgreSQL ``SearchVector`` expression for ``product``.

    Weights:
        A: product name, brand name
        B: category name, SKU, supplier SKU, model number, barcode, GTIN
        C: short description, specs, features
        D: long description (HTML stripped), meta fields, collection titles

    Args:
        product (Product): saved product instance.

    Returns:
        SearchVector: combined weighted search vector expression.
    """
    brand_name = product.brand.name if product.brand_id and product.brand else ""
    category_name = (
        product.category.name if product.category_id and product.category else ""
    )
    collection_titles = " ".join(
        product.collection_memberships.filter(collection__is_active=True).values_list(
            "collection__name", flat=True
        )
    )
    specs_text = _flatten_json_text(product.specs)
    features_text = _flatten_json_text(product.features)

    weight_a = " ".join(
        part
        for part in (_indexable_text(product.name), _indexable_text(brand_name))
        if part
    )
    weight_b = " ".join(
        part
        for part in (_indexable_text(category_name), _code_variants_text(product))
        if part
    )
    weight_c = " ".join(
        part
        for part in (
            _indexable_text(product.short_description),
            _indexable_text(specs_text),
            _indexable_text(features_text),
        )
        if part
    )
    weight_d = " ".join(
        part
        for part in (
            _indexable_text(product.description),
            _indexable_text(product.meta_title),
            _indexable_text(product.meta_description),
            _indexable_text(collection_titles),
        )
        if part
    )

    return (
        SearchVector(
            Value(weight_a, output_field=TextField()), weight="A", config="english"
        )
        + SearchVector(
            Value(weight_b, output_field=TextField()), weight="B", config="english"
        )
        + SearchVector(
            Value(weight_c, output_field=TextField()), weight="C", config="english"
        )
        + SearchVector(
            Value(weight_d, output_field=TextField()), weight="D", config="english"
        )
    )


def update_product_search_vector(product):
    """Persist the computed ``search_vector`` for ``product`` on PostgreSQL.

    Uses ``QuerySet.update()`` to avoid re-triggering ``post_save`` signals.
    No-ops on non-PostgreSQL backends.

    Args:
        product (Product): the product to index.
    """
    if connection.vendor != "postgresql" or not product.pk:
        return
    vector = build_product_search_vector(product)
    Product.objects.filter(pk=product.pk).update(search_vector=vector)


def _tsquery_from_phrase(phrase, operator="&"):
    """Build a prefix-enabled raw ``SearchQuery`` string for ``phrase``.

    Args:
        phrase (str): normalized lowercase phrase.
        operator (str): ``"&"`` for AND, ``"|"`` for OR.

    Returns:
        SearchQuery | None: compiled raw tsquery, or ``None`` if no tokens.
    """
    tokens = [tok for tok in _WORD_SEPARATOR.split(phrase) if tok]
    if not tokens:
        return None
    parts = [f"{tok}:*" if len(tok) >= 2 else tok for tok in tokens]
    return SearchQuery(f" {operator} ".join(parts), config="english", search_type="raw")


def _combined_tsqueries(terms):
    """Return ``(and_query, or_query)`` ``SearchQuery`` objects for ``terms``."""
    and_query = None
    or_query = None
    for term in terms:
        term_and = _tsquery_from_phrase(term, "&")
        if term_and is not None:
            and_query = term_and if and_query is None else (and_query | term_and)
        tokens = [tok for tok in _WORD_SEPARATOR.split(term) if len(tok) >= 2]
        if len(tokens) > 1:
            term_or = _tsquery_from_phrase(term, "|")
            if term_or is not None:
                or_query = term_or if or_query is None else (or_query | term_or)
    return and_query, or_query


def _compact_code_filter(compact_terms):
    """Build an exact/contains filter across identifier fields for compact codes."""
    query = Q()
    for code in compact_terms:
        if not code:
            continue
        query |= Q(sku__iexact=code)
        query |= Q(supplier_sku__iexact=code)
        query |= Q(barcode__iexact=code)
        query |= Q(gtin__iexact=code)
        query |= Q(manufacturer_model_number__iexact=code)
        query |= Q(sku__icontains=code)
        query |= Q(supplier_sku__icontains=code)
        query |= Q(manufacturer_model_number__icontains=code)
    return query


def _matching_related_ids(model, tokens, active_only=False, use_trigram=False):
    """Return ids of related rows whose name matches any token or trigram.

    Args:
        model (type): ``Brand`` or ``Category``.
        tokens (list[str]): query variants or tokens.
        active_only (bool): when True, only active rows are considered.
        use_trigram (bool): when True on Postgres, include trigram similarity.

    Returns:
        list[int]: matching primary keys.
    """
    query = Q()
    for token in tokens:
        if not token:
            continue
        query |= Q(name__icontains=token)
        if use_trigram and len(token) >= MIN_TRIGRAM_LENGTH:
            query |= Q(name__trigram_similar=token)
    if not query:
        return []
    rows = model.objects.filter(query)
    if active_only:
        rows = rows.filter(is_active=True)
    return list(rows.values_list("pk", flat=True))


def _postgres_search_filter(raw, terms):
    """Build a layered PostgreSQL filter: exact codes, FTS, and trigrams.

    Args:
        raw (str): original raw search query.
        terms (list[str]): expanded query variants.

    Returns:
        Q: the combined filter.
    """
    normalized = normalize_search_term(raw)
    compact_query = compact_code(raw)
    query = Q()

    # 1. Exact and separator-stripped identifier matching
    raw_stripped = (raw or "").strip()
    if raw_stripped:
        query |= Q(sku__iexact=raw_stripped)
        query |= Q(supplier_sku__iexact=raw_stripped)
        query |= Q(barcode__iexact=raw_stripped)
        query |= Q(gtin__iexact=raw_stripped)
        query |= Q(manufacturer_model_number__iexact=raw_stripped)
    if compact_query:
        query |= _compact_code_filter([compact_query])

    # 2. Weighted full-text search on stored search_vector
    and_tsquery, _ = _combined_tsqueries(terms)
    if and_tsquery is not None:
        query |= Q(search_vector=and_tsquery)

    # 3. Trigram word/string similarity for typos and substring codes
    # Hyphenated or digit-bearing queries (e.g. "FRG-300") are SKU/model
    # fragments where trigram similarity would match neighboring codes like
    # "FRG-200", so keep SKU/model matching exact/substring for those.
    sku_is_precise = any(
        "-" in term or any(ch.isdigit() for ch in term) for term in terms
    )
    word_tokens = [tok for tok in normalized.split() if len(tok) >= MIN_TRIGRAM_LENGTH]
    for term in terms:
        if len(term) >= MIN_TRIGRAM_LENGTH:
            query |= Q(name__trigram_word_similar=term)
            query |= Q(name__trigram_similar=term)
            if sku_is_precise:
                query |= Q(sku__icontains=term)
                query |= Q(manufacturer_model_number__icontains=term)
            else:
                query |= Q(sku__trigram_similar=term)
                query |= Q(manufacturer_model_number__trigram_similar=term)
        else:
            query |= Q(name__icontains=term)
            query |= Q(sku__icontains=term)
            query |= Q(manufacturer_model_number__icontains=term)

    for tok in word_tokens:
        query |= Q(name__trigram_word_similar=tok)

    related_tokens = list(dict.fromkeys(terms + word_tokens))
    brand_ids = _matching_related_ids(Brand, related_tokens, use_trigram=True)
    category_ids = _matching_related_ids(
        Category, related_tokens, active_only=True, use_trigram=True
    )
    if brand_ids:
        query |= Q(brand_id__in=brand_ids)
    if category_ids:
        query |= Q(category_id__in=category_ids)

    return query


def _fallback_search_filter(raw, terms):
    """Build a portable token-based filter for non-PostgreSQL backends.

    Args:
        raw (str): original raw query.
        terms (list[str]): expanded query variants.

    Returns:
        Q: the combined filter.
    """
    query = Q()
    raw_stripped = (raw or "").strip()
    compact_query = compact_code(raw)
    if raw_stripped:
        query |= Q(sku__iexact=raw_stripped)
        query |= Q(supplier_sku__iexact=raw_stripped)
        query |= Q(barcode__iexact=raw_stripped)
        query |= Q(gtin__iexact=raw_stripped)
        query |= Q(manufacturer_model_number__iexact=raw_stripped)
    if compact_query:
        query |= _compact_code_filter([compact_query])

    for term in terms:
        tokens = [tok for tok in _WORD_SEPARATOR.split(term) if tok]
        if not tokens:
            continue
        term_q = Q()
        for tok in tokens:
            tok_q = (
                Q(name__icontains=tok)
                | Q(sku__icontains=tok)
                | Q(supplier_sku__icontains=tok)
                | Q(manufacturer_model_number__icontains=tok)
                | Q(barcode__icontains=tok)
                | Q(gtin__icontains=tok)
                | Q(short_description__icontains=tok)
                | Q(description__icontains=tok)
                | Q(specs__icontains=tok)
                | Q(features__icontains=tok)
                | Q(brand__name__icontains=tok)
                | Q(category__name__icontains=tok)
            )
            term_q &= tok_q
        query |= term_q
    return query


def filter_products_by_search(queryset, raw):
    """Filter products by a typo-tolerant, synonym-aware search term.

    Empty or whitespace-only queries leave the queryset untouched.

    Args:
        queryset (QuerySet): the product queryset to filter.
        raw (str | None): the raw search term.

    Returns:
        QuerySet: products matching at least one expanded term.
    """
    terms = expand_search_terms(raw)
    if not terms:
        return queryset
    if connection.vendor == "postgresql":
        normalized = normalize_search_term(raw)
        word_tokens = [
            tok for tok in normalized.split() if len(tok) >= MIN_TRIGRAM_LENGTH
        ]
        filtered = queryset.filter(_postgres_search_filter(raw, terms))
        # Multi-word OR fallback: if AND/trigram returns nothing for a
        # multi-word query, broaden to FTS OR so partial matches still surface.
        if len(normalized.split()) > 1 and not filtered.exists():
            _, or_tsquery = _combined_tsqueries(terms)
            or_q = Q()
            if or_tsquery is not None:
                or_q |= Q(search_vector=or_tsquery)
            for tok in word_tokens:
                or_q |= Q(name__trigram_word_similar=tok)
            if or_q:
                filtered = queryset.filter(or_q)
        return filtered.distinct()
    return queryset.filter(_fallback_search_filter(raw, terms)).distinct()


def order_products_by_search(queryset, raw):
    """Order products by exact identifier, exact/prefix name, FTS rank, and trigram.

    Tiers:
        0: Exact or compact match on SKU, supplier SKU, barcode, GTIN, or model number.
        1: Exact case-insensitive match on product name.
        2: Prefix match on product name or brand name.
        3: Full-text search match ranked by ``SearchRank`` + trigram similarity.

    Args:
        queryset (QuerySet): the already-filtered product queryset.
        raw (str | None): the raw search term.

    Returns:
        QuerySet: the relevance-ordered queryset with deterministic tiebreaker.
    """
    terms = expand_search_terms(raw)
    if not terms or connection.vendor != "postgresql":
        return queryset

    raw_stripped = (raw or "").strip()
    compact_query = compact_code(raw)

    tier_whens = []
    if raw_stripped:
        tier_whens.extend(
            [
                When(sku__iexact=raw_stripped, then=Value(0)),
                When(supplier_sku__iexact=raw_stripped, then=Value(0)),
                When(barcode__iexact=raw_stripped, then=Value(0)),
                When(gtin__iexact=raw_stripped, then=Value(0)),
                When(manufacturer_model_number__iexact=raw_stripped, then=Value(0)),
            ]
        )
    if compact_query:
        tier_whens.extend(
            [
                When(compact_sku=compact_query, then=Value(0)),
                When(compact_supplier_sku=compact_query, then=Value(0)),
                When(compact_model_num=compact_query, then=Value(0)),
            ]
        )
    for term in terms:
        tier_whens.append(When(name__iexact=term, then=Value(1)))
    for term in terms:
        tier_whens.append(When(name__istartswith=term, then=Value(2)))
        tier_whens.append(When(brand__name__istartswith=term, then=Value(2)))

    tier = Case(*tier_whens, default=Value(3), output_field=IntegerField())

    and_tsquery, or_tsquery = _combined_tsqueries(terms)
    fts_rank_expr = Value(0.0, output_field=FloatField())
    if and_tsquery is not None:
        fts_rank_expr = SearchRank(F("search_vector"), and_tsquery)
    elif or_tsquery is not None:
        fts_rank_expr = SearchRank(F("search_vector"), or_tsquery) * Value(0.5)

    similarities = []
    for term in terms:
        similarities.extend(
            (
                TrigramWordSimilarity(term, "name"),
                TrigramSimilarity("name", term),
                TrigramSimilarity("brand__name", term),
                TrigramSimilarity("category__name", term),
                TrigramSimilarity("sku", term),
                TrigramSimilarity("manufacturer_model_number", term),
            )
        )
    best_similarity = Greatest(*similarities, output_field=FloatField())

    return queryset.annotate(
        compact_sku=Lower(
            Replace(
                Replace(F("sku"), Value("-"), Value("")),
                Value(" "),
                Value(""),
            )
        ),
        compact_supplier_sku=Lower(
            Replace(
                Replace(F("supplier_sku"), Value("-"), Value("")),
                Value(" "),
                Value(""),
            )
        ),
        compact_model_num=Lower(
            Replace(
                Replace(
                    Replace(F("manufacturer_model_number"), Value("-"), Value("")),
                    Value(" "),
                    Value(""),
                ),
                Value("/"),
                Value(""),
            )
        ),
        search_tier=tier,
        search_fts_rank=fts_rank_expr,
        search_similarity=best_similarity,
    ).order_by(
        "search_tier",
        "-search_fts_rank",
        "-search_similarity",
        "-created_at",
        "-id",
    )


def get_did_you_mean(raw):
    """Return a cheap trigram-nearest product, brand, or category name, or None.

    Args:
        raw (str | None): the raw search query.

    Returns:
        str | None: suggested spelling correction, or ``None``.
    """
    normalized = normalize_search_term(raw)
    if len(normalized) < MIN_TRIGRAM_LENGTH or connection.vendor != "postgresql":
        return None

    brand_hit = (
        Brand.objects.annotate(sim=TrigramSimilarity("name", normalized))
        .filter(sim__gte=0.25)
        .order_by("-sim", "name")
        .values_list("name", "sim")
        .first()
    )
    cat_hit = (
        Category.objects.filter(is_active=True)
        .annotate(sim=TrigramSimilarity("name", normalized))
        .filter(sim__gte=0.25)
        .order_by("-sim", "name")
        .values_list("name", "sim")
        .first()
    )
    prod_hit = (
        Product.objects.filter(is_active=True, is_discontinued=False)
        .annotate(sim=TrigramSimilarity("name", normalized))
        .filter(sim__gte=0.25)
        .order_by("-sim", "name")
        .values_list("name", "sim")
        .first()
    )
    candidates = [hit for hit in (brand_hit, cat_hit, prod_hit) if hit is not None]
    if not candidates:
        return None
    best_name, _ = max(candidates, key=lambda item: item[1])
    if best_name.lower() == normalized:
        return None
    return best_name
