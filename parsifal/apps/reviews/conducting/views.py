import json
import logging
import os

from django.conf import settings as django_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum, Value
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.template.context_processors import csrf
from django.urls import reverse as r
from django.utils.html import escape
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

import bibtexparser
import xlwt
from bibtexparser.bparser import BibTexParser

from parsifal.apps.reviews.decorators import author_required
from parsifal.apps.reviews.models import (
    Article,
    DataExtraction,
    DataExtractionField,
    QualityAnswer,
    QualityAssessment,
    QualityQuestion,
    Review,
    SearchSession,
    SelectionCriteria,
    Source,
)
from parsifal.utils.elsevier.client import ElsevierClient
from parsifal.utils.elsevier.exceptions import ElsevierInvalidRequest, ElsevierQuotaExceeded

logger = logging.getLogger(__name__)


@author_required
@login_required
def conducting(request, username, review_name):
    return redirect(r("search_studies", args=(username, review_name)))


@author_required
@login_required
def search_studies(request, username, review_name):
    review = get_object_or_404(Review, name=review_name, author__username__iexact=username)
    sessions = review.get_latest_source_search_strings()
    add_sources = review.sources.exclude(id__in=sessions.values("source__id"))
    database_queries = {}
    try:
        scopus = sessions.filter(source__name__iexact="Scopus")[0]
        database_queries["scopus"] = scopus
    except Exception:
        pass
    try:
        science_direct = sessions.filter(source__name__iexact="Science@Direct")[0]
        database_queries["science_direct"] = science_direct
    except Exception:
        pass
    sources_names = []
    for source in review.sources.all():
        sources_names.append(source.name.lower())
    return render(
        request,
        "conducting/conducting_search_studies.html",
        {
            "review": review,
            "add_sources": add_sources,
            "database_queries": database_queries,
            "sources_names": sources_names,
        },
    )


@author_required
@login_required
@require_POST
def save_source_string(request):
    try:
        review_id = request.POST.get("review-id")
        source_id = request.POST.get("source-id")
        review = Review.objects.get(pk=review_id)
        source = Source.objects.get(pk=source_id)
        search_string = request.POST.get("search_string")
        try:
            search_session = review.get_latest_source_search_strings().get(source=source)
        except SearchSession.DoesNotExist:
            search_session = SearchSession(review=review, source=source)
        search_session.search_string = search_string
        search_session.save()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_source_string(request):
    review_id = request.POST.get("review-id")
    source_id = request.POST.get("source-id")
    review = get_object_or_404(Review, pk=review_id)
    source = get_object_or_404(Source, pk=source_id)
    try:
        search_session = review.get_latest_source_search_strings().get(source=source)
        search_session.delete()
    except SearchSession.DoesNotExist:
        pass
    messages.success(request, "{0} search string removed successfully!".format(source.name))
    return redirect(r("search_studies", args=(review.author.username, review.name)))


@author_required
@login_required
@require_POST
def import_base_string(request):
    try:
        review_id = request.POST.get("review-id")
        source_id = request.POST.get("source-id")
        review = Review.objects.get(pk=review_id)
        source = Source.objects.get(pk=source_id)
        base_search_string = review.get_generic_search_string().search_string
        try:
            search_session = review.get_latest_source_search_strings().get(source=source)
        except SearchSession.DoesNotExist:
            search_session = SearchSession(review=review, source=source)
        search_session.search_string = base_search_string
        search_session.save()
        return HttpResponse(base_search_string)
    except Exception:
        return HttpResponseBadRequest()


def elsevier_search(request, database):
    client = ElsevierClient(django_settings.ELSEVIER_API_KEY)
    query = request.GET.get("query", "")
    query = " ".join(query.split())
    count = request.GET.get("count", "25")
    start = request.GET.get("start", "0")
    try:
        result = {}
        if database == "scopus":
            result = client.search_scopus({"query": query, "count": count, "start": start})
        elif database == "science_direct":
            result = client.search_science_direct({"query": query, "count": count, "start": start})
        data = json.dumps(result)
        return HttpResponse(data, content_type="application/json")
    except ElsevierInvalidRequest:
        return HttpResponseBadRequest(
            "Invalid query. Please verify the syntax of your query before executing a new search."
        )
    except ElsevierQuotaExceeded:
        return HttpResponseBadRequest(
            "Parsifal's search quota on Elsevier's databases exceeded. Please try again later."
        )


@author_required
@login_required
def search_scopus(request):
    return elsevier_search(request, "scopus")


@author_required
@login_required
def search_science_direct(request):
    raise Http404
    # return elsevier_search(request, 'science_direct')


@author_required
@login_required
def import_studies(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)
    sources = []
    for source in review.sources.all():
        sources.append({"source": source, "count": Article.objects.filter(source=source, review=review).count()})
    return render(
        request,
        "conducting/conducting_import_studies.html",
        {"review": review, "sources": sources},
    )


@author_required
@login_required
def study_selection(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)
    try:
        active_tab = int(request.GET["source"])
    except Exception:
        active_tab = -1

    add_sources = review.sources.count()
    import_articles = review.get_source_articles().count()

    steps_messages = []
    if not add_sources:
        steps_messages.append(
            'Use the <a href="{0}#sources-section">planning tab</a> to add sources to your review.'.format(
                r("protocol", args=(username, review_name))
            )
        )
    if not import_articles:
        steps_messages.append(
            'Import the studies using the <a href="{0}">import studies tab</a>.'.format(
                r("import_studies", args=(username, review_name))
            )
        )

    finished_all_steps = len(steps_messages) == 0

    return render(
        request,
        "conducting/conducting_study_selection.html",
        {
            "review": review,
            "active_tab": active_tab,
            "steps_messages": steps_messages,
            "finished_all_steps": finished_all_steps,
        },
    )


def build_quality_assessment_table(request, review, order):
    selected_studies = (
        review.get_accepted_articles()
        .prefetch_related("qualityassessment_set")
        .annotate(score=Coalesce(Sum("qualityassessment__answer__weight"), Value(0.0)))
        .order_by(order)
    )
    quality_questions = review.get_quality_assessment_questions()
    quality_answers = review.get_quality_assessment_answers()

    csrf_token = csrf(request)["csrf_token"]

    quality_index = {}
    for study in selected_studies:
        quality_index[study.pk] = {}
        for qa in study.qualityassessment_set.all():
            quality_index[study.pk][qa.question_id] = qa.answer_id

    if quality_questions and quality_answers:
        str_table = ""
        for study in selected_studies:
            str_table += """
            <div class="panel panel-default panel-quality-assessment">
              <div class="panel-heading">
                <h3 class="panel-title">{0} <small>({4})</small><span class="badge score pull-right">{1}</span></h3>
              </div>

            <table class="table" id="tbl-quality" article-id="{2}" csrf-token="{3}">
                <tbody>""".format(
                escape(study.title), study.score, study.id, csrf_token, escape(study.year)
            )

            for question in quality_questions:
                str_table += '<tr question-id="{question_id}"><td>{question_description}</td>'.format(
                    question_id=question.pk,
                    question_description=escape(question.description),
                )

                question_answer_id = quality_index[study.pk].get(question.pk)

                for answer in quality_answers:
                    selected_answer = ""
                    if answer.id == question_answer_id:
                        selected_answer = " selected-answer"
                    str_table += (
                        '<td class="answer {selected}" answer-id="{answer_id}">{answer_description}</td>'.format(
                            selected=selected_answer,
                            answer_id=answer.pk,
                            answer_description=escape(answer.description),
                        )
                    )
                str_table += "</tr>"

            str_table += "</tbody></table></div>"
        return str_table
    else:
        return ""


@author_required
@login_required
def quality_assessment(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)

    add_sources = review.sources.count()
    import_articles = review.get_source_articles().count()
    select_articles = review.get_accepted_articles().count()
    create_questions = review.get_quality_assessment_questions().count()
    create_answers = review.get_quality_assessment_answers().count()

    steps_messages = []

    if not add_sources:
        steps_messages.append(
            'Use the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/protocol/#sources-section">planning tab</a> to add sources to your review.'
        )
    if not import_articles:
        steps_messages.append(
            'Import the studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/import/">import studies tab</a>.'
        )
    if not select_articles:
        steps_messages.append(
            'Classify the imported studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/studies/">study selection tab</a>.'
        )
    if not create_questions:
        steps_messages.append(
            'Create quality assessment questions using the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/quality/#questions">planning tab</a>.'
        )
    if not create_answers:
        steps_messages.append(
            'Create quality assessment answers using the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/quality/#answers">planning tab</a>.'
        )

    finished_all_steps = len(steps_messages) == 0

    order = "title"
    if "order" in request.GET:
        order = request.GET.get("order")
    elif "quality_assessment_order" in request.session:
        order = request.session.get("quality_assessment_order")
    if order not in ("title", "-title", "year", "-year"):
        order = "title"
    request.session["quality_assessment_order"] = order

    quality_assessment_table = build_quality_assessment_table(request, review, order)

    return render(
        request,
        "conducting/conducting_quality_assessment.html",
        {
            "review": review,
            "steps_messages": steps_messages,
            "quality_assessment_table": quality_assessment_table,
            "finished_all_steps": finished_all_steps,
            "order": order,
        },
    )


def build_data_extraction_field_row(article, field):
    str_field = ""

    extraction = None
    for data_extraction in article.dataextraction_set.all():
        if data_extraction.field_id == field.pk:
            extraction = data_extraction
            break

    if field.field_type == DataExtractionField.BOOLEAN_FIELD:
        true = ""
        false = ""
        if extraction is not None:
            if extraction.get_value():
                true = " selected"
            else:
                false = " selected"

        str_field = """<select name="value" class="form-control">
            <option value="">Select...</option>
            <option value="True"{0}>True</option>
            <option value="False"{1}>False</option>
          </select>""".format(
            true, false
        )

    elif field.field_type == DataExtractionField.DATE_FIELD:
        if extraction is not None:
            value = extraction.get_date_value_as_string()
        else:
            value = ""
        str_field = '<input type="text" class="form-control" name="{0}-{1}-value" maxlength="10" value="{2}">'.format(
            article.id, field.id, escape(value)
        )

    elif field.field_type == DataExtractionField.SELECT_ONE_FIELD:
        str_field = """<select name="{0}-{1}-value" class="form-control">
            <option value="">Select...</option>""".format(
            article.id, field.id
        )
        for value in field.dataextractionlookup_set.all():
            if extraction is not None and extraction.get_value() is not None and extraction.get_value().id == value.id:
                selected = " selected"
            else:
                selected = ""
            str_field += """<option value="{0}"{1}>{2}</option>""".format(value.id, selected, escape(value.value))
        str_field += "</select>"

    elif field.field_type == DataExtractionField.SELECT_MANY_FIELD:
        for value in field.dataextractionlookup_set.all():
            if extraction is not None and value in extraction.get_value():
                checked = " checked"
            else:
                checked = ""
            str_field += (
                '<label class="checkbox-inline">'
                '<input type="checkbox" name="{0}-{1}-value" value="{2}"{3}>{4}'
                "</label> ".format(article.id, field.id, value.id, checked, escape(value.value))
            )

    elif field.field_type == DataExtractionField.STRING_FIELD:
        value = ""
        if extraction is not None:
            value = extraction.get_value()
        str_field = '<textarea class="form-control" name="{0}-{1}-value" rows="3">{2}</textarea>'.format(
            article.id, field.id, escape(value)
        )
    else:
        value = ""
        if extraction is not None:
            value = extraction.get_value()
        str_field = '<input type="text" class="form-control" maxlength="30" name="{0}-{1}-value" value="{2}">'.format(
            article.id, field.id, escape(value)
        )

    return str_field


def build_data_extraction_table(review, is_finished):
    selected_studies = review.get_final_selection_articles().prefetch_related(
        "dataextraction_set__field",
        "dataextraction_set__select_values",
    )
    if is_finished is not None:
        selected_studies = selected_studies.filter(finished_data_extraction=is_finished)
    data_extraction_fields = review.get_data_extraction_fields().prefetch_related("dataextractionlookup_set")
    has_quality_assessment = review.has_quality_assessment_checklist()
    if selected_studies and data_extraction_fields:
        str_table = '<div class="panel-group">'
        for study in selected_studies:
            if has_quality_assessment:
                str_table += """<div class="panel panel-default data-extraction-panel">
                  <div class="panel-heading">
                    <h3 class="panel-title">{0}
                      <span class="badge">{1}</span>""".format(
                    escape(study.title), study.score
                )

                if study.finished_data_extraction:
                    str_table += '<span class="pull-right"><a href="javascript:void(0);" class="js-finished-button js-mark-as-not-finished"><span class="glyphicon glyphicon-check"></span> <span class="action-text">mark as undone</span></a></span>'  # noqa
                else:
                    str_table += '<span class="pull-right"><a href="javascript:void(0);" class="js-finished-button js-mark-as-finished"><span class="glyphicon glyphicon-unchecked"></span> <span class="action-text">mark as done</span></a></span>'  # noqa

                str_table += "</h3></div>"
                str_table += '<div class="panel-body form-horizontal" data-article-id="{0}">'.format(study.id)
            else:
                str_table += """<div class="panel panel-default data-extraction-panel">
                  <div class="panel-heading">
                    <h3 class="panel-title">{1}</h3>
                  </div>
                  <div class="panel-body form-horizontal" data-article-id="{0}">""".format(
                    study.id, escape(study.title)
                )
            for field in data_extraction_fields:
                str_table += """<div class="form-group" data-field-id="{0}">
                    <label class="control-label col-md-2">{1}</label>
                    <div class="col-md-10">{2}<span class="help-block error" style="display: none;"></span>
                    </div>
                </div>
                """.format(
                    field.id, escape(field.description), build_data_extraction_field_row(study, field)
                )
            str_table += "</div></div>"
        str_table += "</div>"
        return str_table
    else:
        return ""


@author_required
@login_required
def data_extraction(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)

    add_sources = review.sources.count()
    import_articles = review.get_source_articles().count()
    select_articles = review.get_accepted_articles().count()
    create_fields = review.get_data_extraction_fields().count()

    steps_messages = []

    if not add_sources:
        steps_messages.append(
            'Use the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/protocol/#sources-section">planning tab</a> to add sources to your review.'
        )
    if not import_articles:
        steps_messages.append(
            'Import the studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/import/">import studies tab</a>.'
        )
    if not select_articles:
        steps_messages.append(
            'Classify the imported studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/studies/">study selection tab</a>.'
        )
    if not create_fields:
        steps_messages.append(
            'Create data extraction fields using the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/extraction/">planning tab</a>.'
        )

    finished_all_steps = not steps_messages

    tab = request.GET.get("tab", "todo")
    if tab not in ["todo", "done", "all"]:
        tab = "todo"

    is_finished = None

    if tab == "todo":
        is_finished = False
    elif tab == "done":
        is_finished = True
    elif tab == "all":
        is_finished = None

    try:
        data_extraction_table = build_data_extraction_table(review, is_finished)
    except Exception:
        logger.exception("An error occurred while trying to build data extraction table.")
        data_extraction_table = "<h3>Something went wrong while rendering the data extraction form.</h3>"

    return render(
        request,
        "conducting/conducting_data_extraction.html",
        {
            "review": review,
            "steps_messages": steps_messages,
            "data_extraction_table": data_extraction_table,
            "finished_all_steps": finished_all_steps,
            "tab": tab,
        },
    )


def bibtex_to_article_object(bib_database, review, source):
    articles = []
    if bib_database:
        for entry in bib_database.entries:
            article = Article()
            try:
                if "id" in entry:
                    article.bibtex_key = entry["id"][:100]
                if "title" in entry:
                    article.title = entry["title"][:1000]
                if "journal" in entry:
                    article.journal = entry["journal"][:1000]
                if "year" in entry:
                    article.year = entry["year"][:10]
                if "author" in entry:
                    article.author = entry["author"][:1000]
                if "abstract" in entry:
                    article.abstract = entry["abstract"][:4000]
                if "pages" in entry:
                    article.pages = entry["pages"][:20]
                if "volume" in entry:
                    article.volume = entry["volume"][:100]
                if "type" in entry:
                    article.document_type = entry["type"][:100]
                elif "document_type" in entry:
                    article.document_type = entry["document_type"][:100]
                if "doi" in entry:
                    article.doi = entry["doi"][:50]
                if "link" in entry:
                    article.url = entry["link"][:500]
                elif "url" in entry:
                    article.url = entry["url"][:500]
                if "affiliation" in entry:
                    article.affiliation = entry["affiliation"][:500]
                if "author_keywords" in entry:
                    article.author_keywords = entry["author_keywords"][:500]
                if "keywords" in entry:
                    article.keywords = entry["keywords"][:500]
                elif "keyword" in entry:
                    article.keywords = entry["keyword"][:500]
                if "publisher" in entry:
                    article.publisher = entry["publisher"][:100]
                if "issn" in entry:
                    article.issn = entry["issn"][:50]
                if "language" in entry:
                    article.language = entry["language"][:50]
                if "note" in entry:
                    article.note = entry["note"][:500]
                article.review = review
                article.source = source
            except Exception:
                continue
            articles.append(article)
    return articles


def _import_articles(request, source, articles):
    if any(articles):
        success = 0
        error = 0
        for article in articles:
            try:
                article.created_by = request.user
                article.save()
                success = success + 1
            except Exception:
                error = error + 1
        if success > 0:
            messages.success(request, "{0} articles successfully imported to {1}!".format(success, source.name))
        if error > 0:
            messages.warning(
                request,
                "{0} articles could not be imported because of invalid format or invalid utf-8 string.".format(error),
            )
    else:
        messages.warning(request, "The bibtex file had no valid entry!")


@author_required
@login_required
@require_POST
def import_bibtex(request):
    review_id = request.POST["review-id"]
    source_id = request.POST["source-id"]

    review = Review.objects.get(pk=review_id)
    source = Source.objects.get(pk=source_id)

    bibtex_file = request.FILES["bibtex"]

    ext = os.path.splitext(bibtex_file.name)[1]
    valid_extensions = [".bib", ".bibtex"]

    if ext in valid_extensions or bibtex_file.content_type == "application/x-bibtex":
        try:
            parser = BibTexParser(common_strings=True)
            bib_database = bibtexparser.load(bibtex_file, parser=parser)
            articles = bibtex_to_article_object(bib_database, review, source)
            _import_articles(request, source, articles)
        except Exception as err:
            logger.exception("An error occurred while trying to parse the bibtex file.")
            detail = str(err)
            messages.error(
                request, _("An error occurred while trying to parse the bibtex file. Error detail: %s") % detail
            )
    else:
        messages.error(request, _("Invalid file type. Only .bib or .bibtex files are accepted."))

    return redirect(r("import_studies", args=(review.author.username, review.name)))


@author_required
@login_required
@require_POST
def import_bibtex_raw_content(request):
    review_id = request.POST.get("review-id")
    source_id = request.POST.get("source-id")
    bibtex_file = request.POST.get("bibtex_file")

    review = Review.objects.get(pk=review_id)
    source = Source.objects.get(pk=source_id)

    parser = BibTexParser(common_strings=True)
    bib_database = bibtexparser.loads(bibtex_file, parser=parser)
    articles = bibtex_to_article_object(bib_database, review, source)
    _import_articles(request, source, articles)

    return redirect(r("import_studies", args=(review.author.username, review.name)))


@author_required
@login_required
def source_articles(request):
    review_id = request.GET["review-id"]
    source_id = request.GET["source-id"]

    review = Review.objects.get(pk=review_id)
    if source_id != "None":
        articles = review.get_source_articles(source_id)
        source = Source.objects.get(pk=source_id)
    else:
        articles = review.get_source_articles()
        source = Source()

    return render(
        request,
        "conducting/partial_conducting_articles.html",
        {"review": review, "source": source, "articles": articles},
    )


@author_required
@login_required
def article_details(request):
    review_id = request.GET["review-id"]
    article_id = request.GET["article-id"]

    review = get_object_or_404(Review, pk=review_id)
    article = get_object_or_404(Article, pk=article_id, review_id=review_id)

    mendeley_files = []
    return render(
        request,
        "conducting/partial_conducting_article_details.html",
        {"review": review, "article": article, "mendeley_files": mendeley_files},
    )


"""
@author_required
@login_required
def articles_upload(request):
    if request.method == 'POST':
        form = ArticleUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = request.FILES['article_file']
            review_id = request.POST.get('review-id')
            review = Review.objects.get(pk=review_id)

            article_id = request.POST.get('article-id')
            article = Article.objects.get(pk=article_id)

            article_file = ArticleFile(review=review,
                    article=article,
                    user=request.user,
                    article_file=uploaded_file,
                    name=uploaded_file.name,
                    size=uploaded_file.size)
            article_file.save()

            results = [ { 'name': article_file.name, 'size': article_file.size } ]

            return HttpResponse(json.dumps(results), content_type='application/json')
        else:
            return HttpResponseBadRequest()
    else:
        return HttpResponseBadRequest()
"""


def build_article_table_row(article):
    name = ""
    if article.created_by:
        name = escape(article.created_by.profile.get_screen_name())
    date = ""
    if article.created_at:
        date = article.created_at.strftime("%d %b %Y %H:%M:%S")

    row = """<tr oid="{0}" article-status="{1}">
            <td><input type="checkbox" value="{0}""></td>
            <td>{2}</td>
            <td>{3}</td>
            <td>{4}</td>
            <td>{5}</td>
            <td>{6}</td>
            <td>{7}</td>
            <td>{8}</td>
            <td>{9}</td>
          </tr>""".format(
        article.id,
        article.status,
        escape(article.bibtex_key),
        escape(article.title),
        escape(article.author),
        escape(article.journal),
        escape(article.year),
        name,
        date,
        article.get_status_html(),
    )
    return row


@author_required
@login_required
def save_article_details(request):
    if request.method == "POST":
        try:
            article_id = request.POST["article-id"]
            review_id = request.POST["review-id"]

            if article_id != "None":
                article = get_object_or_404(Article, pk=article_id, review_id=review_id)
            else:
                source_id = request.POST["source-id"]
                review = get_object_or_404(Review, pk=review_id)
                source = get_object_or_404(Source, pk=source_id)
                article = Article(review=review, source=source)

            article.bibtex_key = request.POST["bibtex-key"][:100]
            article.title = request.POST["title"][:1000]
            article.author = request.POST["author"][:1000]
            article.journal = request.POST["journal"][:1000]
            article.year = request.POST["year"][:10]
            article.pages = request.POST["pages"][:20]
            article.volume = request.POST["volume"][:100]
            article.author = request.POST["author"][:1000]
            article.abstract = request.POST["abstract"][:4000]
            article.document_type = request.POST["document-type"][:100]
            article.doi = request.POST["doi"][:50]
            article.url = request.POST["url"][:500]
            article.affiliation = request.POST["affiliation"][:500]
            article.author_keywords = request.POST["author_keywords"][:500]
            article.keywords = request.POST["keywords"][:500]
            article.publisher = request.POST["publisher"][:100]
            article.issn = request.POST["issn"][:50]
            article.language = request.POST["language"][:50]
            article.note = request.POST["note"][:500]

            article.comments = request.POST["comments"][:4000]
            status = request.POST["status"][:1]
            if status in (Article.UNCLASSIFIED, Article.REJECTED, Article.ACCEPTED, Article.DUPLICATED):
                article.status = status

            selection_criteria_id = request.POST.get("selection_criteria")
            try:
                selection_criteria = SelectionCriteria.objects.get(pk=selection_criteria_id)
                article.selection_criteria = selection_criteria
            except Exception:
                article.selection_criteria = None

            article.updated_by = request.user
            article.save()

            return HttpResponse(build_article_table_row(article))
        except Exception:
            return HttpResponseBadRequest()
    else:
        return HttpResponseBadRequest()


@author_required
@login_required
def save_quality_assessment(request):
    try:
        article_id = request.POST["article-id"]
        question_id = request.POST["question-id"]
        answer_id = request.POST["answer-id"]

        article = Article.objects.get(pk=article_id)
        question = QualityQuestion.objects.get(pk=question_id)
        answer = QualityAnswer.objects.get(pk=answer_id)

        quality_assessment, created = QualityAssessment.objects.get_or_create(article=article, question=question)
        quality_assessment.answer = answer
        quality_assessment.save()

        return HttpResponse(article.get_score())
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def quality_assessment_detailed(request):
    try:
        review_id = request.GET["review-id"]
        review = Review.objects.get(pk=review_id)
        order = request.session.get("quality_assessment_order", "title")
        quality_assessment_table = build_quality_assessment_table(request, review, order)
        return render(
            request,
            "conducting/partial_conducting_quality_assessment_detailed.html",
            {"review": review, "quality_assessment_table": quality_assessment_table, "order": order},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def quality_assessment_summary(request):
    try:
        review_id = request.GET["review-id"]
        review = Review.objects.get(pk=review_id)
        return render(
            request,
            "conducting/partial_conducting_quality_assessment_summary.html",
            {"review": review},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def multiple_articles_action_remove(request):
    try:
        article_ids = request.POST["article_ids"]
        article_ids_list = article_ids.split("|")
        if article_ids_list:
            review_id = request.POST["review-id"]
            review = get_object_or_404(Review, pk=review_id)
            review.article_set.filter(pk__in=article_ids_list).delete()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def multiple_articles_action_unclassify(request):
    try:
        article_ids = request.POST["article_ids"]
        article_ids_list = article_ids.split("|")
        if article_ids_list:
            review_id = request.POST["review-id"]
            review = get_object_or_404(Review, pk=review_id)
            review.article_set.filter(pk__in=article_ids_list).update(status=Article.UNCLASSIFIED)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def multiple_articles_action_accept(request):
    try:
        article_ids = request.POST["article_ids"]
        article_ids_list = article_ids.split("|")
        if article_ids_list:
            review_id = request.POST["review-id"]
            review = get_object_or_404(Review, pk=review_id)
            review.article_set.filter(pk__in=article_ids_list).update(status=Article.ACCEPTED)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def multiple_articles_action_reject(request):
    try:
        article_ids = request.POST["article_ids"]
        article_ids_list = article_ids.split("|")
        if article_ids_list:
            review_id = request.POST["review-id"]
            review = get_object_or_404(Review, pk=review_id)
            review.article_set.filter(pk__in=article_ids_list).update(status=Article.REJECTED)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def multiple_articles_action_duplicated(request):
    try:
        article_ids = request.POST["article_ids"]
        article_ids_list = article_ids.split("|")
        if article_ids_list:
            review_id = request.POST["review-id"]
            review = get_object_or_404(Review, pk=review_id)
            review.article_set.filter(pk__in=article_ids_list).update(status=Article.DUPLICATED)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def save_data_extraction(request):
    try:
        article_id = request.POST["article-id"]
        field_id = request.POST["field-id"]
        value = request.POST["value"]

        article = Article.objects.get(pk=article_id)
        field = DataExtractionField.objects.get(pk=field_id)
        if article.review.is_author_or_coauthor(request.user):
            data_extraction, created = DataExtraction.objects.get_or_create(article=article, field=field)
            data_extraction.set_value(value)
            data_extraction.save()
            return HttpResponse()
        else:
            return HttpResponseBadRequest()
    except Exception as e:
        return HttpResponseBadRequest(e)


@author_required
@login_required
def save_data_extraction_status(request):
    try:
        article_id = request.POST.get("article-id")
        action = request.POST.get("action")
        is_finished = action == "mark_as_done"

        article = Article.objects.get(pk=article_id)
        article.finished_data_extraction = is_finished
        article.save()
        return HttpResponse()
    except Exception as e:
        return HttpResponseBadRequest(e)


@author_required
@login_required
def find_duplicates(request):
    review_id = request.GET["review-id"]
    review = Review.objects.get(pk=review_id)
    duplicates = review.get_duplicate_articles()
    return render(request, "conducting/partial_conducting_find_duplicates.html", {"duplicates": duplicates})


@author_required
@login_required
def resolve_duplicated(request):
    try:
        article_id = request.POST["article-id"]
        article = Article.objects.get(pk=article_id)
        if article.review.is_author_or_coauthor(request.user):
            article.status = Article.DUPLICATED
            article.save()
            return HttpResponse()
        else:
            return HttpResponseBadRequest()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def resolve_all(request):
    try:
        review_id = request.POST["review-id"]
        review = Review.objects.get(pk=review_id)
        duplicates = review.get_duplicate_articles()
        articles_to_update = []
        for duplicate in duplicates:
            for i in range(1, len(duplicate)):
                duplicate[i].status = Article.DUPLICATED
                articles_to_update.append(duplicate[i])
        Article.objects.bulk_update(articles_to_update, fields=("status",))
        return HttpResponse(",".join([str(article.pk) for article in articles_to_update]))
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def new_article(request):
    review_id = request.GET["review-id"]
    source_id = request.GET["source-id"]
    review = Review.objects.get(pk=review_id)
    source = Source.objects.get(pk=source_id)
    article = Article(review=review, source=source)
    return render(request, "conducting/partial_conducting_article_details.html", {"article": article})


@author_required
@login_required
def data_analysis(request, username, review_name):
    review = get_object_or_404(Review, name=review_name, author__username__iexact=username)
    return render(request, "conducting/conducting_data_analysis.html", {"review": review})


def articles_selection_chart(request):
    review_id = request.GET["review-id"]
    review = Review.objects.get(pk=review_id)
    selected_articles = review.get_accepted_articles()
    articles = []
    for source in review.sources.all():
        count = review.get_source_articles(source.id).count()
        accepted_count = selected_articles.filter(source__id=source.id).count()
        articles.append(source.name + ":" + str(count) + ":" + str(accepted_count))
    return HttpResponse(",".join(articles))


def articles_per_year(request):
    review_id = request.GET["review-id"]
    review = get_object_or_404(Review, pk=review_id)
    final_ids = list(review.get_final_selection_articles().values_list("id", flat=True))
    final_articles = (
        Article.objects.filter(id__in=final_ids).values("year").annotate(count=Count("id")).order_by("-year")
    )
    articles = []
    for article in final_articles:
        try:
            articles.append(article["year"] + ":" + str(article["count"]))
        except Exception:
            pass
    return HttpResponse(",".join(articles))


@author_required
@login_required
@require_POST
def add_source_string(request):
    review_id = request.POST.get("review-id")
    review = get_object_or_404(Review, pk=review_id)
    source_ids = request.POST.getlist("source")
    for source_id in source_ids:
        try:
            source = Source.objects.get(pk=source_id)
            exists = SearchSession.objects.filter(review=review, source=source).exists()
            if not exists:
                search_session = SearchSession(review=review, source=source)
                search_session.save()
        except Source.DoesNotExist:
            pass
    review.save()
    messages.success(request, "Sources search string successfully added to the review!")
    return redirect(r("search_studies", args=(review.author.username, review.name)))


@author_required
@login_required
@require_POST
def export_results(request):
    review_id = request.POST.get("review-id")
    review = get_object_or_404(Review, pk=review_id)
    articles = review.get_source_articles()

    response = HttpResponse(content_type="application/ms-excel")
    response["Content-Disposition"] = "attachment; filename=articles.xls"
    wb = xlwt.Workbook(encoding="utf-8")
    ws = wb.add_sheet("Articles")

    row_num = 0

    columns = [
        ("bibtex_key", 2000),
        ("title", 2000),
        ("author", 2000),
        ("journal", 2000),
        ("year", 2000),
        ("source", 2000),
        ("pages", 2000),
        ("volume", 2000),
        ("abstract", 2000),
        ("document_type", 2000),
        ("doi", 2000),
        ("url", 2000),
        ("affiliation", 2000),
        ("author_keywords", 2000),
        ("keywords", 2000),
        ("publisher", 2000),
        ("issn", 2000),
        ("language", 2000),
        ("note", 2000),
        ("selection_criteria", 2000),
        ("created_at", 2000),
        ("updated_at", 2000),
        ("created_by", 2000),
        ("updated_by", 2000),
        ("status", 2000),
        ("comments", 2000),
    ]

    font_style = xlwt.XFStyle()
    font_style.font.bold = True

    for col_num in range(len(columns)):
        ws.write(row_num, col_num, columns[col_num][0], font_style)
        # set column width
        ws.col(col_num).width = columns[col_num][1]

    font_style = xlwt.XFStyle()
    row_num += 1

    for article in articles:
        try:
            row = [
                article.bibtex_key,
                article.title,
                article.author,
                article.journal,
                article.year,
                (article.source.name if article.source else ""),
                article.pages,
                article.volume,
                article.abstract,
                article.document_type,
                article.doi,
                article.url,
                article.affiliation,
                article.author_keywords,
                article.keywords,
                article.publisher,
                article.issn,
                article.language,
                article.note,
                (article.selection_criteria.description if article.selection_criteria else ""),
                article.created_at.replace(tzinfo=None),
                article.updated_at.replace(tzinfo=None),
                (article.created_by.username if article.created_by else ""),
                (article.updated_by.username if article.updated_by else ""),
                article.get_status_display(),
                article.comments,
            ]
            for col_num in range(len(row)):
                ws.write(row_num, col_num, row[col_num], font_style)
        except Exception as e:
            ws.write(row_num, 0, "Error: {0}".format(e), font_style)

        row_num += 1

    wb.save(response)
    return response


@author_required
@login_required
@require_POST
def export_data_extraction(request):
    review_id = request.POST.get("review-id")
    review = get_object_or_404(Review, pk=review_id)

    selected_studies = review.get_final_selection_articles()
    data_extraction_fields = review.get_data_extraction_fields()

    response = HttpResponse(content_type="application/ms-excel")
    response["Content-Disposition"] = "attachment; filename=data_extraction.xls"
    wb = xlwt.Workbook(encoding="utf-8")
    ws = wb.add_sheet("Articles")

    row_num = 0

    columns = [
        ("article", 2000),
    ]
    for field in data_extraction_fields:
        columns.append((field.description, 2000))

    font_style = xlwt.XFStyle()
    font_style.font.bold = True

    for col_num in range(len(columns)):
        ws.write(row_num, col_num, columns[col_num][0], font_style)
        # set column width
        ws.col(col_num).width = columns[col_num][1]

    font_style = xlwt.XFStyle()
    row_num += 1

    for article in selected_studies:
        try:
            row = [
                article.title,
            ]
            for field in data_extraction_fields:
                try:
                    de = DataExtraction.objects.get(article=article, field=field)
                    if de.field.field_type == DataExtractionField.DATE_FIELD:
                        field_value = de.get_date_value_as_string()
                    elif de.field.field_type == DataExtractionField.SELECT_ONE_FIELD:
                        select_one_field = de._get_select_one_value()
                        if select_one_field:
                            field_value = select_one_field.value
                        else:
                            field_value = ""
                    elif de.field.field_type == DataExtractionField.SELECT_MANY_FIELD:
                        field_value = ", ".join(de._get_select_many_value().values_list("value", flat=True))
                    else:
                        field_value = de.value
                except DataExtraction.DoesNotExist:
                    field_value = ""
                row.append(field_value)

            for col_num in range(len(row)):
                ws.write(row_num, col_num, row[col_num], font_style)
        except Exception as e:
            ws.write(row_num, 0, "Error: {0}".format(e), font_style)

        row_num += 1

    wb.save(response)
    return response
