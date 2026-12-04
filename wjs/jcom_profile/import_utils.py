"""Utility functions used only during data import."""

import re
from collections import namedtuple
from typing import Optional

import lxml.html
import pycountry
import pytz
import requests
from core.models import Account, Country
from django.conf import settings
from django.db.models import OuterRef, QuerySet, Subquery
from django.utils.module_loading import import_string
from lxml.html import HtmlElement
from submission import models as submission_models
from submission.models import Article, ArticleAuthorOrder
from utils.logger import get_logger

from wjs.jcom_profile import models as wjs_models

logger = get_logger(__name__)

rome_timezone = pytz.timezone("Europe/Rome")

# Non-peer reviewd sections (#200)
NON_PEER_REVIEWED = ("Editorial", "Commentary")

JOURNALS_DATA = {
    "JCOM": {
        "inception_year": 2001,
        "correspondence_source": "jcom",
        "wjapp_url": getattr(settings, "WJAPP_JCOM_URL", "https://jcom.sissa.it/jcom/services/jsonpublished"),
        "wjapp_api_key": "WJAPP_JCOM_APIKEY",
        # Default order of sections in any issue.
        # It is not possible to mix different types (e.g. A1 E1 A2...)
        "section_order": {
            "Editorial": (1, "Editorials"),
            "Article": (2, "Articles"),
            "Review Article": (3, "Review Articles"),
            "Practice Insight": (4, "Practice Insights"),
            "Essay": (5, "Essays"),
            "Focus": (6, "Focus"),
            "Commentary": (7, "Commentaries"),
            "Letter": (8, "Letters"),
            "Book Review": (9, "Book Reviews"),
            "Conference Review": (10, "Conference Reviews"),
        },
        "expected_languages": ("und",),
    },
    "JCOMAL": {
        "inception_year": 2017,
        "correspondence_source": "jcomal",
        "wjapp_url": getattr(settings, "WJAPP_JCOMAL_URL", "https://jcomal.sissa.it/jcomal/services/jsonpublished"),
        "wjapp_api_key": "WJAPP_JCOMAL_APIKEY",
        "section_order": {
            "Editorial": (1, "Editorials"),
            "Article": (2, "Articles"),
            "Review Article": (3, "Review Articles"),
            "Practice Insight": (4, "Practice Insights"),
            "Essay": (5, "Essays"),
            "Focus": (6, "Focus"),
            "Commentary": (7, "Commentaries"),
            "Letter": (8, "Letters"),
            "Review": (9, "Reviews"),
        },
        "expected_languages": ("es", "pt-br"),
    },
    "JHEP": {
        "inception_year": 1997,
        "correspondence_source": "jhep",
        "wjapp_url": getattr(
            settings,
            "WJAPP_JHEP_URL",
            "https://robur.sissamedialab.it/test-migration-jhep/jhep/services/jsonpublished",
        ),
        "wjapp_api_key": "WJAPP_JHEP_APIKEY",
        "section_order": {
            "Article": (2, "Articles"),
        },
        "expected_languages": ("en"),
    },
    "JCAP": {
        "inception_year": 2002,
        "correspondence_source": "jcap",
        "wjapp_url": getattr(
            settings,
            "WJAPP_JCAP_URL",
            "https://robur.sissamedialab.it/jcap-sissa/jcap/services/jsonpublished",
        ),
        "wjapp_api_key": "WJAPP_JCAP_APIKEY",
        "section_order": {
            "Paper": (2, "Papers"),
            "Erratum": (3, "Errata"),
            "Addendum": (4, "Addenda"),
        },
        "expected_languages": ("en"),
    },
}


# wjapp:janeway country names complete mapping
COUNTRIES_MAPPING = {
    "Bolivia (Plurinational State of)": "Bolivia, Plurinational State of",
    "Bonaire, Saint Eustatius and Saba": "Bonaire, Sint Eustatius and Saba",
    "British Indian Ocean Territory (the)": "British Indian Ocean Territory",
    "British Virgin Islands": "Virgin Islands, British",
    "Cabo Verde": "Cape Verde",
    "Cocos (Keeling) Islands (the)": "Cocos (Keeling) Islands",
    "Congo (the Democratic Republic of the)": "Congo, The Democratic Republic of the",
    "Congo (the)": "Congo",
    "Cook Islands (the)": "Cook Islands",
    "Côte d`Ivoire": "Côte d'Ivoire",
    "Czechia": "Czech Republic",
    "Dominican Republic (the)": "Dominican Republic",
    "Eswatini": "Swaziland",
    "Falkland Islands (the) [Malvinas]": "Falkland Islands (Malvinas)",
    "Faroe Islands (the)": "Faroe Islands",
    "French Southern Territories (the)": "French Southern Territories",
    "Gambia (the)": "Gambia",
    "Holy See (the)": "Holy See (Vatican City State)",
    "Iran (Islamic Republic of)": "Iran, Islamic Republic of",
    "Korea (the Democratic People`s Republic of)": "Korea, Democratic People's Republic of",
    "Korea (the Republic of)": "Korea, Republic of",
    "Lao People`s Democratic Republic (the)": "Lao People's Democratic Republic",
    "Marshall Islands (the)": "Marshall Islands",
    "Micronesia (Federated States of)": "Micronesia, Federated States of",
    "Moldova (the Republic of)": "Moldova, Republic of",
    "Netherlands (the)": "Netherlands",
    "Niger (the)": "Niger",
    "North Macedonia": "Macedonia, Republic of",
    "Northern Mariana Islands (the)": "Northern Mariana Islands",
    "Palestine": "Palestine, State of",
    "Philippines (the)": "Philippines",
    "Russian Federation (the)": "Russian Federation",
    "Sudan (the)": "Sudan",
    "Syrian Arab Republic (the)": "Syrian Arab Republic",
    "Taiwan": "Taiwan, Province of China",
    "Tanzania, the United Republic of": "Tanzania, United Republic of",
    "Turks and Caicos Islands (the)": "Turks and Caicos Islands",
    "United Arab Emirates (the)": "United Arab Emirates",
    "United Kingdom of Great Britain and Northern Ireland (the)": "United Kingdom",
    "United States Minor Outlying Islands (the)": "United States Minor Outlying Islands",
    "United States of America (the)": "United States",
    "Venezuela (Bolivarian Republic of)": "Venezuela, Bolivarian Republic of",
    "Virgin Islands (U.S.)": "Virgin Islands, U.S.",
    "Western Sahara*": "Western Sahara",
}

# Map wjapp article types to Janeway section names
SECTIONS_MAPPING = {
    "editorial": "Editorial",
    "article": "Article",
    "review article": "Review Article",
    "practice insight": "Practice Insight",
    "essay": "Essay",
    "focus": "Focus",
    "commentary": "Commentary",
    "comment": "Commentary",  # comment ↔ commentary
    "letter": "Letter",
    "book review": "Book Review",
    "conference review": "Conference Review",
    "review": "Review",
    "paper": "Paper",
    "erratum": "Erratum",
    "addendum": "Addendum",
}

JANEWAY_LANGUAGES_BY_CODE = {t[0]: t[1] for t in submission_models.LANGUAGE_CHOICES}
assert len(JANEWAY_LANGUAGES_BY_CODE) == len(submission_models.LANGUAGE_CHOICES)


def admin_fake_request():
    FakeRequest = namedtuple("FakeRequest", ["user"])
    # Use a "technical account" (that is created if not already present)
    admin, _ = Account.objects.get_or_create(
        email="wjs-support@sissamedialab.it",
        defaults={
            "first_name": "WJS",
            "last_name": "Support",
            "is_staff": True,
            "is_admin": True,
            "is_active": True,
            "is_superuser": True,
        },
    )
    fake_request = FakeRequest(user=admin)
    return fake_request


def query_wjapp_by_pubid(pubid, url="https://jcom.sissa.it/jcom/services/jsonpublished", api_key="WJAPP_JCOM_APIKEY"):
    """Get data from wjapp."""
    apikey = getattr(settings, api_key)
    params = {
        "pubId": pubid,
        "apiKey": apikey,
    }
    response = requests.get(url=url, params=params)
    if response.status_code != 200:
        logger.warning(
            "Got HTTP code %s from wjapp (%s) for %s",
            response.status_code,
            url,
            pubid,
        )
        return {}
    return response.json()


def set_author_country(author: Account, data: dict):
    """Set the author's country according to wjapp info."""
    country_name = data["countryName"]
    if country_name is None:
        logger.warning("No country for %s", data["userCod"])
        return
    country_name = COUNTRIES_MAPPING.get(country_name, country_name)
    try:
        country = Country.objects.get(name=country_name)
    except Country.DoesNotExist:
        logger.error("""Unknown country "%s" for %s""", country_name, data["userCod"])
        return

    if author.country:
        if author.country != country:
            logger.warning(f"Different country {country} for author {author.email} ({author.country}).")
    else:
        author.country = country
        author.save()


def drop_render_galley(article):
    """Clean up only render galley of an article."""
    # TODO: check if render_galley is removed also from article.galley_set
    if article.render_galley:
        for file_obj in article.render_galley.images.all():
            file_obj.delete()
        article.render_galley.images.clear()
        article.render_galley.file.delete()
        article.render_galley.file = None
        article.render_galley.delete()
        article.render_galley = None
        article.save()


def drop_existing_galleys(article):
    """Clean up all existing galleys of an article."""
    for galley in article.galley_set.all():
        for file_obj in galley.images.all():
            file_obj.delete()
        galley.images.clear()
        galley.file.delete()
        galley.file = None
        galley.delete()
    article.galley_set.clear()
    article.render_galley = None
    article.save()


def decide_galley_label(file_name: str, file_mimetype: str):
    """
    Decide the galley's label.

    Generally, we want the galleys of translations to indicate their language,
    while we don't need to indicate the language of the main galley,
    because that's already defined by the article's language.

    We expect the given filename to included a conventional "flag" to indicate that the file is a translation,
    for those, we include the language code in the galley label.

    E.g.
    - FILENAME              ⇨ LABEL
    - g_por_translation.pdf ⇨ PDF (por)
    - g_eng_translation.pdf ⇨ PDF (eng)
    - g_spa.pdf             ⇨ PDF
    """

    # Remember that we can have ( PDF + EPUB galley ) x languages (usually two),
    # so a label of just "PDF" might not be sufficient.
    translation_match = re.search(r"_([a-z]{2,3})_translation\.", file_name)
    mime_to_extension = {
        "application/pdf": "PDF",
        "application/pdf+zip": "PDF",
        "application/epub+zip": "EPUB",
        "application/xml": "XML",
    }
    label = mime_to_extension.get(file_mimetype)
    if label is None:
        logger.error("""Unknown mime type "%s" for %s""", file_mimetype, file_name)
        label = "Other"
    language = None
    if translation_match is not None:
        language = translation_match.group(1)
        label = f"{label} ({language})"
    return (label, language)


def set_language(article, language):
    logger.critical("Function changed. Don't use me!")


def set_language_specific_field(article, field, value, clear_en=False):
    """Set the given field for the article's language to given value.

    Warning: I'm not going to "save()" the article!

    We only know about JCOMAL, all other journals we just se the field.
    """
    if article.journal.code != "JCOMAL":
        setattr(article, field, value)
        return

    if not article.language:
        logger.error(f"No language set for {article.get_identifier('pubid')}")
        return

    # Remember that article.language is alpha3, but modeltranslation's adapted fields are alpha2
    lang_obj = pycountry.languages.get(alpha_3=article.language)
    if lang_obj is None:
        logger.error(
            'Unknown language code "%s" for %s. Keeping default "English"',
            article.language,
            article.get_identifier("pubid"),
        )
        return

    language_specific_field = f"{field}_{lang_obj.alpha_2}"
    if not hasattr(article, language_specific_field):
        logger.error(f"Article {article.get_identifier('pubid')} has no field {language_specific_field}. Unexpected!")
        return

    setattr(article, language_specific_field, value)

    # This is mainly a workaround for the fact that I use `title` to
    # create the article.  There could be better ways but it doesn't
    # seem worth the effort. See
    # e.g. https://django-modeltranslation.readthedocs.io/en/latest/usage.html#multilingual-manager-1
    if clear_en:
        en_field = f"{field}_en"
        setattr(article, en_field, None)

    article.save()


def sync_frozen_authors_with_authors(article: Article):
    """Reset frozen authors and recreate them from authors respecting the order."""

    raise DeprecationWarning("Since Janeway 1.8 this does not work anymore.")
    # FIXME: Since Janeway 1.8 this does not work anymore: one must ensure frozen authors are set during the normal
    #  workflow
    # Sync A.authors and A.frozen_authors
    # Note that there is a pre-delete signal on FrozenAuthors
    # that removes all authors/authors-order from the article
    # so we delete the FAs and then have to reset A.authors and their order
    subq = Subquery(
        ArticleAuthorOrder.objects.filter(
            article=article,
            author__id=OuterRef("id"),
        ).values_list("order"),
    )
    good_authors = list(article.authors.all().annotate(order=subq).order_by("order").values_list("id", flat=True))
    submission_models.FrozenAuthor.objects.filter(article=article).delete()
    ArticleAuthorOrder.objects.filter(article=article).delete()
    article.authors.set(good_authors)
    [
        ArticleAuthorOrder.objects.create(article=article, author_id=au_id, order=i)
        for i, au_id in enumerate(good_authors, start=1)
    ]
    article.snapshot_authors()


def publish_article(article: Article):
    """Publish an article."""
    # see src/journal/views.py:1078
    article.stage = submission_models.STAGE_PUBLISHED

    # Since Janeway 1.8 we no longer need to sync frozen authors with authors

    article.close_core_workflow_objects()
    if article.date_published < article.issue.date_published:
        article.issue.date = article.date_published
        article.issue.save()
    article.save()
    logger.debug(f"Article {article.get_identifier('pubid')} run through Janeway's publication process")


def promote_headings(html: HtmlElement):
    """Promote all h2-h6 headings by one level."""
    for level in range(2, 7):
        for heading in html.findall(f".//h{level}"):
            heading.tag = f"h{level - 1}"


def drop_tableofcontents(html: HtmlElement):
    """Drop the "manual" TOC present in Drupal body content."""
    tocs = html.find_class("tableofcontents")
    if len(tocs) == 0:
        logger.warning("No TOC in WRITEME!!!")
        return

    if len(tocs) > 1:
        logger.error("Multiple TOCs in WRITEME!!!")

    tocs[0].drop_tree()


def drop_header(html: HtmlElement):
    """Drop the header/front matter present in JQuant body content."""
    headers = html.xpath(".//header")
    if len(headers) == 0:
        logger.warning("No header in HTML.")
        return

    if len(headers) > 1:
        logger.error("Multiple headers in HTML.")

    headers[0].drop_tree()


def drop_toc(html: HtmlElement):
    """Drop the "manual" TOC present in JQuant body content."""
    tocs = html.find_class("toc")
    if len(tocs) == 0:
        logger.warning("No TOC in WRITEME!!!")
        return

    if len(tocs) > 1:
        logger.error("Multiple TOCs in WRITEME!!!")

    tocs[0].drop_tree()


def drop_how_to_cite(html: HtmlElement, lang="eng"):
    """Drop the "manual" How-to-cite present in Drupal body content."""
    how_to_cite = {
        "eng": "How to cite",
        "spa": "Cómo citar",
        "por": "Como citar",
        "deu": "Wie man zitiert",
        "fra": "Comment citer",
        "ita": "Come citare",
    }
    # It is possible that the <h2> contains <a>s, so a xpath query
    # such as .//h2[text()='How to cite'] might not be sufficient.
    try:
        htc_h2 = [element for element in html.findall(".//h2") if how_to_cite[lang] in element.text_content()]
    except KeyError:
        msg = f"No how-to-cite translation for language {lang}. HTML galley might be wrong."
        logger.error(msg)
        raise Exception(msg)

    if len(htc_h2) == 0:
        logger.warning("No How-to-cite in HTML.")
        return

    if len(htc_h2) > 1:
        logger.error("Multiple How-to-cites in HTML.")

    htc_h2 = htc_h2[0]
    max_expected = 3
    count = 0
    while True:
        # we are going to `drop_tree` this element, so `getnext()`
        # should provide for new elments
        p = htc_h2.getnext()
        count += 1
        if count > max_expected:
            logger.warning("Too many elements after How-to-cite's H2 in HTML.")
            break
        if p is None:
            break
        if p.tag != "p":
            break
        if p.text is not None and p.text.strip() == "":
            p.drop_tree()
            break
        p.drop_tree()

    htc_h2.drop_tree()


def extract_reviews_info(maketitle: HtmlElement) -> Optional[HtmlElement]:
    """Extract Book and Conference Review info from div.maketitle."""
    # The part that we are interested in starts with a <h2> (please
    # note that this method is called _after_ headings have been
    # promoted), then some texts and <br>s.
    # It should be at the end of the div.maketitle. E.g.:
    #
    # For a CONFERENCE review
    # ...
    #   <h2 class="likesectionHead"><a id="x1-3000"/>Contents</h2>
    #
    #   <h2 class="likesectionHead"><a id="x1-4000"/>Reviewed Conference<a id="Q1-1-7"/></h2>
    #   Forum Wissenschaftskommunikation 2022<br>
    #   Leibniz Universit&#228;t, Hannover, Germany, 4&#8211;6 October 2022
    # </div>
    # ...
    #
    # OR, for a BOOK review
    # ...
    #   <h2 class="likesectionHead"><a id="x1-3000"/>Contents</h2>
    #
    #   <h2 class="likesectionHead"><a id="x1-4000"></a>Reviewed Book<a id="Q1-1-7"></a></h3>
    #   Christiansen, J. (2023).<br>
    #   Building Science Graphics: an... diagrams and visualizations.<br>
    #   Boca Raton &amp; Oxon: CRC Press
    # </div>
    # ...
    #
    # Per evitare questo, dovremmo spostare il comando al di fuori del maketitle
    #
    header: HtmlElement = None
    found = False
    for header in maketitle.findall("h2"):
        if header_text := header.text_content():
            if header_text.startswith("Reviewed"):
                found = True
                break

    if not found:
        return None

    logger.debug(f'Found "{header_text}"')
    review_header_index = maketitle.index(header)

    # I prefer to have an element to move around
    wrapper = lxml.html.etree.Element("div")
    wrapper.append(header)
    # Let's also encapsulate the text in a <p>
    p = lxml.html.etree.SubElement(wrapper, "p")
    p.text = header.tail
    header.tail = None

    # For a conference review, I expect header + title + venue = 3 items
    # For a book review, I expect header + author + title + publisher = 4 items
    index_from_bottom = review_header_index - len(maketitle) - 1
    if index_from_bottom not in (-3, -4):
        logger.warning("Please check info about review in the galley.")

    elements_to_keep = maketitle[review_header_index:]
    for element in elements_to_keep:
        p.append(element)
    return wrapper


def drop_frontmatter(html: HtmlElement):
    """Drop <head> and the div.maketitle, but keep reivews info if present."""
    heads = html.findall("head")

    if len(heads) != 1:
        logger.error(f"Found {len(heads)} (expected 1). Proceeding anyway")
    for head in heads:
        html.remove(head)

    maketitle: HtmlElement = html.find(".//div[@class='maketitle']")
    if maketitle is None:
        logger.error("No <div class='maketitle'> found!")
        return

    review_data = extract_reviews_info(maketitle)
    if review_data is not None:
        html.insert(0, review_data)

    maketitle.drop_tree()


def remove_images_dimensions(html: HtmlElement):
    """Remove dimensions from <img> tags, let Janeway decide."""
    for img in html.findall(".//img"):
        if "width" in img.attrib:
            del img.attrib["width"]
        if "height" in img.attrib:
            del img.attrib["height"]


def standalone_html_to_fragment(html_element: HtmlElement):
    """Replace tag <html> with a <div> and drop tag <body>."""
    if html_element.tag != "html":
        logger.debug("No <html> tag found as root element. Nothing to do.")
        return
    html_element.tag = "div"
    html_element.find(".//body").drop_tag()


def standalone_jquant_html_to_fragment(html_element: HtmlElement) -> HtmlElement:
    """Return the tree inside <body>, if present; otherwise return the original element."""
    body_elements = html_element.xpath("//body")
    if not body_elements:
        logger.debug("No <body> tag found. Nothing to do.")
        return html_element

    fragment = lxml.html.Element("div")
    body = body_elements[0]

    fragment.text = body.text
    body.text = None
    for child in body:
        fragment.append(child)

    return fragment


def process_body(body: str, journal, lang="eng") -> bytes:
    """Rewrite and adapt body / full-text HTML to match Janeway's expectations.

    Take care of
    - TOC (heading levels)
    - how-to-cite

    Images included in body are done elsewhere since they require an existing galley.
    """
    _process_function = import_string(
        settings.PROCESS_BODY_FUNCTION.get(journal, settings.PROCESS_BODY_FUNCTION[None])
    )
    return _process_function(body, lang=lang)


def _process_body_wjapp(body: str, lang="eng") -> bytes:
    """Rewrite and adapt body / full-text HTML to match Janeway's expectations for wjapp styles HTML.

    Take care of
    - TOC (heading levels)
    - how-to-cite

    Images included in body are done elsewhere since they require an existing galley.
    """
    html = lxml.html.fromstring(body)
    standalone_html_to_fragment(html)

    # src/themes/material/assets/toc.js expects
    # - the root element of the article must have id="main_article"
    html.set("id", "main_article")
    # - the headings that go in the toc must be h2-level, but Drupal has them at h3-level
    promote_headings(html)
    drop_tableofcontents(html)
    drop_how_to_cite(html, lang=lang)
    drop_frontmatter(html)
    remove_images_dimensions(html)
    return lxml.html.tostring(html)


def _process_body_jquant(body: str, lang="eng") -> bytes:
    """Rewrite and adapt body / full-text HTML to match Janeway's expectations for JQuant styles HTML.

    Take care of
    - TOC (heading levels)
    - how-to-cite

    Images included in body are done elsewhere since they require an existing galley.
    """
    html = standalone_jquant_html_to_fragment(lxml.html.fromstring(body))

    # src/themes/material/assets/toc.js expects
    # - the root element of the article must have id="main_article"
    html.set("id", "main_article")
    # - the headings that go in the toc must be h2-level, but Drupal has them at h3-level
    promote_headings(html)
    drop_toc(html)
    drop_header(html)
    remove_images_dimensions(html)
    return lxml.html.tostring(html)


def evince_language_from_filename_and_article(filename: str, article):
    """Evince the galley's language from its filename.

    NB: in JCOMAL, the main galley (which is never English) does not
    have the lang. indication in the filename. We hope that the
    article's language has been set correctly...

    """
    if "_es" in filename:
        return "spa"
    if "_pt" in filename:
        return "por"
    return article.language


def check_mappings(
    mappings: QuerySet[wjs_models.Correspondence],
    imported_email: str,
    imported_usercod: str,
    imported_source: str,
) -> wjs_models.Correspondence:
    """Run throught the given mappings comparing them to info from the XML.

    If necessary update one mapping or add a new one.
    """
    # Sanity check: all mapping with the same source/usercod or email
    # should point to the same account.
    accounts = [mapping.account for mapping in mappings]
    if len(set(accounts)) != 1:
        logger.critical(
            f"More than 1 mapping from {imported_source}/{imported_usercod}, but they point to different accounts!"
            " You should quit and check your DB!",
        )
        return mappings.first()

    try:
        full_match = mappings.get(
            user_cod=imported_usercod,
            source=imported_source,
            email__iexact=imported_email,
        )
    except wjs_models.Correspondence.DoesNotExist:
        pass
    else:
        return full_match

    # If we get here, we are sure that there is no full-match (same
    # source/usercod/email wrt XML) in the Correspondence table.

    # Let's see if we have an "incomplete" match (i.e. same
    # source/usercod, but missing email)
    try:
        match = mappings.get(
            user_cod=imported_usercod,
            source=imported_source,
            email__isnull=True,
        )
    except wjs_models.Correspondence.DoesNotExist:
        pass
    else:
        logger.info(f"Setting {imported_email} onto previously empty mapping {match.id}")
        match.email = imported_email
        match.save()
        return match

    # If we get here, then there is not mapping with the
    # source/usercod/email under consideration, so we should add one
    #
    # NB: we don't check if the imported_email is the same as the
    # account.email. The new mapping is not however redundand, since
    # it is a proof that the imported_email also exists/existed in the
    # source.
    account = mappings.first().account
    new_mapping = wjs_models.Correspondence.objects.create(
        user_cod=imported_usercod,
        source=imported_source,
        email=imported_email,
        account=account,
    )
    logger.warning(
        f"Created new mapping {imported_source}/{imported_usercod}/{imported_email} for account {account}.",
    )
    return new_mapping
