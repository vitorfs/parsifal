from django.test import TestCase
from django.urls import reverse

from parsifal.apps.reviews.models import Article, QualityAnswer, QualityAssessment, QualityQuestion
from parsifal.apps.reviews.tests.factories import ReviewFactory


class ArticlesPerYearTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.review = ReviewFactory(quality_assessment_cutoff_score=0.5)
        cls.url = reverse("reviews:conducting:articles_per_year")

    def create_article(self, key, year="2020", status=Article.ACCEPTED):
        return Article.objects.create(review=self.review, bibtex_key=key, year=year, status=status)

    def assert_counts(self, expected):
        response = self.client.get(self.url, {"review-id": self.review.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode(), expected)

    def test_multiple_questions_count_each_article_once(self):
        articles = [self.create_article("a"), self.create_article("b")]
        answer = QualityAnswer.objects.create(review=self.review, description="Yes", weight=1.0)
        for description in ("Clear aims?", "Valid methods?", "Supported conclusions?"):
            question = QualityQuestion.objects.create(review=self.review, description=description)
            for article in articles:
                QualityAssessment.objects.create(article=article, question=question, answer=answer)

        self.assert_counts("2020:2")

    def test_cutoff_applies_to_each_article_in_the_same_year(self):
        question = QualityQuestion.objects.create(review=self.review, description="Clear aims?")
        for description, weight in QualityAnswer.SUGGESTED_ANSWERS:
            answer = QualityAnswer.objects.create(review=self.review, description=description, weight=weight)
            QualityAssessment.objects.create(
                article=self.create_article(description), question=question, answer=answer
            )

        self.assert_counts("2020:1")

    def test_without_checklist_counts_all_accepted_articles(self):
        self.create_article("a")
        self.create_article("b")
        self.create_article("c", year="2021")

        self.assert_counts("2021:1,2020:2")

    def test_excludes_rejected_articles(self):
        self.create_article("a")
        self.create_article("b", status=Article.REJECTED)

        self.assert_counts("2020:1")
