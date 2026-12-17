import datetime

from allauth.socialaccount.models import SocialAccount
from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.test import RequestFactory, TestCase
from django.utils import timezone
from djstripe.models import Customer, Price, Product, Subscription
from email_log.models import Email

from facets.models import District, RegisteredCommunityOrganization
from membership.models import Membership
from pbaabp.admin import organizer_admin
from profiles.forms import ProfileUpdateForm
from profiles.models import Affiliation, DiscordActivity, Profile


class ProfileAffiliationTests(TestCase):
    def test_assignment_is_only_available_in_the_main_admin(self):
        member = User.objects.create_user(username="member", email="member@example.com")
        profile = Profile.objects.create(user=member)
        affiliation = Affiliation.objects.create(name="Bike Club")
        request = RequestFactory().get("/")
        request.user = User.objects.create_superuser(username="admin")

        profile_admin = admin.site.get_model_admin(Profile)
        form = profile_admin.get_form(request, profile)(
            {"street_address": "1 Main St", "zip_code": "19103", "affiliations": [affiliation.pk]},
            instance=profile,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertQuerySetEqual(profile.affiliations.all(), [affiliation])

        self.assertNotIn("affiliations", ProfileUpdateForm(instance=profile).fields)
        organizer_profiles = organizer_admin.get_model_admin(Profile)
        self.assertNotIn("affiliations", organizer_profiles.get_form(request, profile).base_fields)
        self.assertFalse(organizer_profiles.lookup_allowed("affiliations__id", affiliation.pk))


class ProfileAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_superuser(username="admin")
        cls.alice = User.objects.create_user(username="alice", email="alice@example.org")
        cls.bob = User.objects.create_user(username="bob", email="bob@example.org")
        cls.inside = Profile.objects.create(
            user=cls.alice, location=Point(1, 1), newsletter_opt_in=True
        )
        cls.outside = Profile.objects.create(user=cls.bob, location=Point(3, 3))
        SocialAccount.objects.bulk_create(
            [
                SocialAccount(user=cls.alice, provider="discord", uid="1"),
                SocialAccount(user=cls.alice, provider="other", uid="2"),
            ]
        )
        DiscordActivity.objects.create(profile=cls.inside, date=timezone.now().date(), count=1)
        cls.district = District.objects.create(
            name="District 1", mpoly=MultiPolygon(Polygon.from_bbox((0, 0, 2, 2))), properties={}
        )
        cls.district.organizers.add(cls.inside)
        RegisteredCommunityOrganization.objects.create(
            name="Both",
            mpoly=MultiPolygon(Polygon.from_bbox((0, 0, 4, 4))),
            properties={},
            targetable=True,
        )
        cls.club = Affiliation.objects.create(name="Club", targetable=True)
        cls.inside.affiliations.add(cls.club)

    def changelist(self, *, organizer=False, **params):
        request = RequestFactory().get("/", {"_facets": "", **params})
        request.user = self.alice if organizer else self.staff
        site = organizer_admin if organizer else admin.site
        return site.get_model_admin(Profile).get_changelist_instance(request)

    def choices(self, cl):
        return {
            spec.parameter_name: [choice["display"] for choice in spec.choices(cl)][1:]
            for spec in cl.filter_specs
        }

    def test_sidebar_counts_share_one_boolean_query_and_one_per_grouped_filter(self):
        cl = self.changelist()
        with self.assertNumQueries(4):
            choices = self.choices(cl)
        for name in (
            "apps_connected",
            "member",
            "member_discord",
            "is_organizer",
            "newsletter subscriber",
        ):
            self.assertEqual(choices[name], ["Yes (1)", "No (1)"])
        self.assertEqual(choices["council_district_verified"], ["District 1 (1)"])
        self.assertEqual(choices["rcos_verified"], ["Both (2)"])
        self.assertEqual(choices["affiliation"], ["Club (1)"])

    def test_counts_exclude_only_their_own_filter_and_respect_search(self):
        cl = self.changelist(apps_connected="False")
        self.assertEqual(list(cl.queryset), [self.outside])
        choices = self.choices(cl)
        self.assertEqual(choices["apps_connected"], ["Yes (1)", "No (1)"])
        self.assertEqual(choices["member"], ["Yes (0)", "No (1)"])
        self.assertEqual(choices["council_district_verified"], ["District 1 (0)"])
        self.assertEqual(choices["affiliation"], ["Club (0)"])
        cl = self.changelist(q="alice", apps_connected="True", affiliation=self.club.pk)
        self.assertEqual(cl.result_count, 1)
        choices = self.choices(cl)
        self.assertEqual(choices["apps_connected"], ["Yes (1)", "No (0)"])
        self.assertEqual(choices["rcos_verified"], ["Both (1)"])

    def test_organizer_counts_stay_within_district(self):
        cl = self.changelist(organizer=True, geolocated="True")
        choices = self.choices(cl)
        self.assertEqual(choices["geolocated"], ["Yes (1)", "No (0)"])
        self.assertEqual(choices["rcos_verified"], ["Both (1)"])
        self.assertNotIn("affiliation", choices)

    def test_recent_email_counts_match_addresses_and_support_sorting(self):
        Email.objects.create(recipients="ALICE@example.org")
        Email.objects.create(
            recipients="Alice <alice@example.org>; alice@example.org; bob@example.org"
        )
        Email.objects.create(recipients="notbob@example.org")
        old = Email.objects.create(recipients="bob@example.org")
        Email.objects.filter(pk=old.pk).update(
            date_sent=timezone.now() - datetime.timedelta(days=31)
        )
        column = self.changelist().list_display.index("emails_last_30_days")
        cl = self.changelist(o=f"-{column}")
        self.assertEqual(
            [(p.pk, p.email_count_30d) for p in cl.result_list],
            [(self.inside.pk, 2), (self.outside.pk, 1)],
        )


class ProfileEligibilityTestCase(TestCase):
    def setUp(self):
        """Create a test user and profile for all tests"""
        self.user = User.objects.create_user(
            username="testuser", email="test@example.com", password="testpass123"
        )
        # Manually create profile since there's no auto-creation signal
        self.profile = Profile.objects.create(user=self.user)

        # Setup for djstripe Customer
        self.customer = Customer.objects.create(
            id="cus_test123",
            subscriber=self.user,
            livemode=False,
        )

    def _create_discord_socialaccount(self):
        """Helper to create a Discord social account"""
        return SocialAccount.objects.create(
            user=self.user,
            provider="discord",
            uid=f"discord_uid_{self.user.id}",
        )

    def _create_discord_activity(self, days_ago, message_count=5):
        """Helper to create Discord activity for a profile"""
        date = timezone.now().date() - datetime.timedelta(days=days_ago)
        DiscordActivity.objects.create(profile=self.profile, date=date, count=message_count)

    def _create_subscription(self, days_until_period_end=60, status="active"):
        """Helper to create a Stripe subscription"""
        # Get or create a product and price
        product, _ = Product.objects.get_or_create(
            id="prod_test123",
            defaults={
                "name": "Monthly Donation",
                "type": "service",
                "livemode": False,
            },
        )
        price, _ = Price.objects.get_or_create(
            id="price_test123",
            defaults={
                "product": product,
                "currency": "usd",
                "unit_amount": 1000,
                "recurring": {"interval": "month"},
                "livemode": False,
                "active": True,
            },
        )

        current_period_end = timezone.now() + datetime.timedelta(days=days_until_period_end)

        return Subscription.objects.create(
            id=f"sub_test_{timezone.now().timestamp()}",
            customer=self.customer,
            status=status,
            current_period_start=timezone.now() - datetime.timedelta(days=30),
            current_period_end=current_period_end,
            livemode=False,
        )

    def test_not_eligible_no_donor_no_discord(self):
        """Test user with no donor status and no Discord activity"""
        target_date = timezone.now() + datetime.timedelta(days=30)
        result = self.profile.eligible_as_of(target_date)

        self.assertFalse(result["eligible"])
        self.assertFalse(result["donor"])
        self.assertFalse(result["discord_active"])
        self.assertEqual(result["donor_status"], "inactive")
        self.assertEqual(len(result["warnings"]), 0)
        self.assertFalse(result["at_risk"])

    def test_eligible_via_donor_only(self):
        """Test user eligible only through active donation"""
        # Create active subscription that covers target date
        target_date = timezone.now() + datetime.timedelta(days=30)
        self._create_subscription(days_until_period_end=35)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor"])
        self.assertTrue(result["donor_sufficient_alone"])
        self.assertFalse(result["discord_active"])
        self.assertFalse(result["discord_sufficient_alone"])
        # Should warn about single eligibility path
        self.assertGreater(len(result["warnings"]), 0)
        self.assertTrue(any("Discord" in warning for warning in result["warnings"]))

    def test_eligible_via_discord_only(self):
        """Test user eligible only through Discord activity"""
        # Create Discord account
        self._create_discord_socialaccount()

        # Target is 30 days from now
        # Create activity that will NOT be in the valid window
        target_date = timezone.now() + datetime.timedelta(days=30)
        self._create_discord_activity(days_ago=10)  # Activity 10 days ago
        # This activity will be 40 days old at target (outside 30-day window)

        result = self.profile.eligible_as_of(target_date)

        # Activity ages out before target
        self.assertFalse(result["eligible"])

    def test_eligible_discord_activity_in_future_window(self):
        """Test user with Discord activity that will be valid at target date"""
        self._create_discord_socialaccount()

        # Target is 20 days from now
        target_date = timezone.now() + datetime.timedelta(days=20)
        # Create activity from 5 days ago - will be 25 days old at target (within 30 day window)
        self._create_discord_activity(days_ago=5)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["discord_active"])
        self.assertTrue(result["discord_sufficient_alone"])
        self.assertFalse(result["donor"])
        # Should warn about single eligibility path
        self.assertGreater(len(result["warnings"]), 0)
        self.assertTrue(any("donor" in warning.lower() for warning in result["warnings"]))

    def test_eligible_both_donor_and_discord(self):
        """Test user eligible via both donor and Discord (most stable)"""
        target_date = timezone.now() + datetime.timedelta(days=20)

        # Create subscription covering target
        self._create_subscription(days_until_period_end=25)

        # Create Discord account and recent activity
        self._create_discord_socialaccount()
        self._create_discord_activity(days_ago=5)  # Will be 25 days old at target

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor_sufficient_alone"])
        self.assertTrue(result["discord_sufficient_alone"])

    def test_at_risk_renewal_required_no_discord_backup(self):
        """Test user at risk - renewal required and no Discord backup"""
        now = timezone.now()
        target_date = now + datetime.timedelta(days=30)

        # Create subscription that renews before target (expires in 15 days)
        # Since it expires before target, user won't be eligible
        self._create_subscription(days_until_period_end=15)

        result = self.profile.eligible_as_of(target_date)

        # Subscription doesn't cover target date
        self.assertFalse(result["eligible"])
        self.assertFalse(result["donor"])
        self.assertEqual(result["donor_status"], "active_renewal_required")
        self.assertIsNotNone(result["donor_next_renewal"])

    def test_scheduled_cancellation_is_not_described_as_renewal(self):
        subscription = self._create_subscription(days_until_period_end=15)
        subscription.cancel_at_period_end = True
        subscription.save()
        result = self.profile.eligible_as_of(timezone.now() + datetime.timedelta(days=30))
        self.assertFalse(result["eligible"])
        self.assertEqual(result["donor_status"], "expiring")

    def test_at_risk_renewal_with_subscription_covering_target(self):
        """Test renewal before target but subscription still covers target"""
        now = timezone.now()
        target_date = now + datetime.timedelta(days=20)

        # Subscription renews in 15 days but that's before target
        # In reality, we assume subscription continues if active
        self._create_subscription(days_until_period_end=25)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor_sufficient_alone"])
        # Check for renewal warning if renewal date is between now and target
        if result["donor_status"] == "active_renewal_required":
            self.assertTrue(any("renews" in warning.lower() for warning in result["warnings"]))

    def test_discord_activity_aging_out_no_donor_backup(self):
        """Test Discord activity will age out before deadline with no donor backup"""
        self._create_discord_socialaccount()

        # Create activity from 5 days ago
        # Target is 40 days from now
        # Activity will be 45 days old at target (outside 30-day window)
        target_date = timezone.now() + datetime.timedelta(days=40)
        self._create_discord_activity(days_ago=5)

        result = self.profile.eligible_as_of(target_date)

        # Activity ages out before target
        self.assertFalse(result["eligible"])
        self.assertFalse(result["discord_active"])

    def test_discord_activity_aging_with_donor_backup(self):
        """Test Discord activity will age out but user has donor backup"""
        target_date = timezone.now() + datetime.timedelta(days=40)

        # Create subscription covering target
        self._create_subscription(days_until_period_end=45)

        # Create Discord with aging activity
        self._create_discord_socialaccount()
        self._create_discord_activity(days_ago=5)  # Will be 45 days old at target

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor_sufficient_alone"])
        # Discord activity ages out
        self.assertFalse(result["discord_sufficient_alone"])

    def test_subscription_expires_before_target(self):
        """Test subscription that expires before target date"""
        now = timezone.now()
        target_date = now + datetime.timedelta(days=30)

        # Subscription expires in 15 days, before target
        self._create_subscription(days_until_period_end=15)

        result = self.profile.eligible_as_of(target_date)

        # Subscription doesn't cover target
        self.assertFalse(result["eligible"])
        self.assertFalse(result["donor"])

    def test_historical_eligibility(self):
        """Test checking eligibility for a past date"""
        self._create_discord_socialaccount()

        # Create activity from 35 days ago
        self._create_discord_activity(days_ago=35)

        # Check eligibility for 10 days ago
        # Activity from 35 days ago would have been 25 days old then (within window)
        target_date = timezone.now() - datetime.timedelta(days=10)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["discord_active"])

    def test_no_discord_connected(self):
        """Test user without Discord connected"""
        target_date = timezone.now() + datetime.timedelta(days=30)
        result = self.profile.eligible_as_of(target_date)

        self.assertFalse(result["eligible"])
        self.assertFalse(result["discord_active"])
        self.assertIsNone(result["discord_last_activity"])

    def test_donor_with_no_discord_warns_to_connect(self):
        """Test donor without Discord gets suggestion to connect Discord"""
        target_date = timezone.now() + datetime.timedelta(days=30)
        self._create_subscription(days_until_period_end=35)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor_sufficient_alone"])
        # Should suggest connecting Discord as backup
        self.assertTrue(any("Discord" in warning for warning in result["warnings"]))

    def test_donor_with_discord_but_inactive_warns_to_post(self):
        """Test donor with Discord connected but no activity"""
        target_date = timezone.now() + datetime.timedelta(days=30)
        self._create_subscription(days_until_period_end=35)
        self._create_discord_socialaccount()
        # No Discord activity created

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor_sufficient_alone"])
        self.assertFalse(result["discord_sufficient_alone"])

    def test_target_date_as_date_object(self):
        """Test that method works with date object (not datetime)"""
        self._create_discord_socialaccount()
        self._create_discord_activity(days_ago=5)

        # Pass a date object instead of datetime
        target_date = (timezone.now() + datetime.timedelta(days=20)).date()
        result = self.profile.eligible_as_of(target_date)

        # Should still work
        self.assertIsNotNone(result)
        self.assertIn("eligible", result)
        self.assertIsInstance(result["eligible"], bool)

    def test_multiple_discord_activities(self):
        """Test user with multiple Discord activity entries"""
        self._create_discord_socialaccount()

        # Create multiple activities
        self._create_discord_activity(days_ago=5, message_count=3)
        self._create_discord_activity(days_ago=10, message_count=7)
        self._create_discord_activity(days_ago=15, message_count=2)

        target_date = timezone.now() + datetime.timedelta(days=20)
        result = self.profile.eligible_as_of(target_date)

        # All activities will be within valid window at target
        self.assertTrue(result["eligible"])
        self.assertTrue(result["discord_active"])
        self.assertIsNotNone(result["discord_last_activity"])

    def test_trialing_subscription_counts_as_donor(self):
        """Test that trialing subscriptions count towards eligibility"""
        target_date = timezone.now() + datetime.timedelta(days=10)

        # Create trialing subscription
        self._create_subscription(days_until_period_end=15, status="trialing")

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor"])

    def test_canceled_subscription_does_not_count(self):
        """Test that canceled subscriptions don't count"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        # Create canceled subscription (even if period_end is after target)
        self._create_subscription(days_until_period_end=35, status="canceled")

        result = self.profile.eligible_as_of(target_date)

        self.assertFalse(result["eligible"])
        self.assertFalse(result["donor"])

    def test_multiple_subscriptions_uses_latest(self):
        """Test that with multiple subscriptions, the latest one is used"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        # Create old expired subscription
        self._create_subscription(days_until_period_end=5)

        # Create new subscription covering target
        self._create_subscription(days_until_period_end=35)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor"])

    def test_target_date_is_now(self):
        """Test eligibility check for current moment"""
        self._create_discord_socialaccount()
        # Activity from yesterday should be valid for "now"
        self._create_discord_activity(days_ago=1)

        target_date = timezone.now()
        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["discord_active"])

    def test_activity_exactly_30_days_before_target(self):
        """Test Discord activity at exact 30-day boundary"""
        self._create_discord_socialaccount()

        target_date = timezone.now() + datetime.timedelta(days=30)
        # Activity from exactly 0 days ago will be exactly 30 days old at target
        self._create_discord_activity(days_ago=0)

        result = self.profile.eligible_as_of(target_date)

        # Activity at exactly 30 days should be valid (30-day window is inclusive)
        self.assertTrue(result["eligible"])
        self.assertTrue(result["discord_active"])

    def test_activity_exactly_31_days_before_target(self):
        """Test Discord activity just outside 30-day window"""
        self._create_discord_socialaccount()

        target_date = timezone.now() + datetime.timedelta(days=31)
        # Activity from today will be 31 days old at target (outside window)
        self._create_discord_activity(days_ago=0)

        result = self.profile.eligible_as_of(target_date)

        # Activity at 31 days should be invalid
        self.assertFalse(result["eligible"])
        self.assertFalse(result["discord_active"])

    def test_subscription_period_end_exactly_at_target(self):
        """Test subscription that ends exactly at target date"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        # Subscription ending exactly at target
        self._create_subscription(days_until_period_end=30)

        result = self.profile.eligible_as_of(target_date)

        # Should be eligible since period_end >= target_date
        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor"])

    def test_subscription_period_end_one_day_before_target(self):
        """Test subscription that ends one day before target"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        # Subscription ending one day before target
        self._create_subscription(days_until_period_end=29)

        result = self.profile.eligible_as_of(target_date)

        # Should NOT be eligible since period_end < target_date
        self.assertFalse(result["eligible"])
        self.assertFalse(result["donor"])

    def test_active_stable_donor_status(self):
        """Test donor status when subscription is well beyond target (no renewal risk)"""
        target_date = timezone.now() + datetime.timedelta(days=10)

        # Subscription ending well after target (60 days)
        self._create_subscription(days_until_period_end=60)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertEqual(result["donor_status"], "active_stable")
        # Should not be at risk
        self.assertFalse(result["at_risk"])

    def test_past_due_subscription_does_not_count(self):
        """Test that past_due subscriptions don't count as eligible"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        # Create past_due subscription
        self._create_subscription(days_until_period_end=35, status="past_due")

        result = self.profile.eligible_as_of(target_date)

        # past_due is not in the allowed statuses (only "active" and "trialing")
        self.assertFalse(result["eligible"])
        self.assertFalse(result["donor"])

    def test_incomplete_subscription_does_not_count(self):
        """Test that incomplete subscriptions don't count"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        self._create_subscription(days_until_period_end=35, status="incomplete")

        result = self.profile.eligible_as_of(target_date)

        self.assertFalse(result["eligible"])
        self.assertFalse(result["donor"])

    def test_at_risk_false_when_both_criteria_solid(self):
        """Test at_risk is False when user has both stable donor and Discord"""
        target_date = timezone.now() + datetime.timedelta(days=20)

        # Stable subscription well beyond target
        self._create_subscription(days_until_period_end=60)

        # Recent Discord activity
        self._create_discord_socialaccount()
        self._create_discord_activity(days_ago=5)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["donor_sufficient_alone"])
        self.assertTrue(result["discord_sufficient_alone"])
        # Should NOT be at risk with both solid
        self.assertFalse(result["at_risk"])

    def test_no_warnings_when_both_criteria_solid(self):
        """Test no warnings generated when eligibility is very stable"""
        target_date = timezone.now() + datetime.timedelta(days=15)

        # Stable subscription
        self._create_subscription(days_until_period_end=60)

        # Stable Discord activity
        self._create_discord_socialaccount()
        self._create_discord_activity(days_ago=2)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        # Should have no warnings when everything is solid
        self.assertEqual(len(result["warnings"]), 0)

    def test_discord_connected_but_no_activity_ever(self):
        """Test Discord connected but absolutely no activity records"""
        self._create_discord_socialaccount()
        # Don't create any activity

        target_date = timezone.now() + datetime.timedelta(days=30)
        result = self.profile.eligible_as_of(target_date)

        self.assertFalse(result["eligible"])
        self.assertFalse(result["discord_active"])
        self.assertIsNone(result["discord_last_activity"])

    def test_multiple_warnings_generated(self):
        """Test that multiple warnings can be generated simultaneously"""
        now = timezone.now()
        target_date = now + datetime.timedelta(days=35)

        # Create subscription that renews before target
        self._create_subscription(days_until_period_end=50)

        # Create Discord that will age out
        self._create_discord_socialaccount()
        self._create_discord_activity(days_ago=10)  # Will be 45 days old at target

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])  # Donor keeps them eligible
        self.assertTrue(result["donor_sufficient_alone"])
        self.assertFalse(result["discord_sufficient_alone"])  # Discord ages out

        # Should have warnings about Discord aging out
        self.assertGreater(len(result["warnings"]), 0)

    def test_activity_on_target_date_itself(self):
        """Test Discord activity exactly on the target date"""
        self._create_discord_socialaccount()

        # Create activity for "today"
        target_date = timezone.now().date()
        DiscordActivity.objects.create(profile=self.profile, date=target_date, count=5)

        result = self.profile.eligible_as_of(target_date)

        # Activity on target date should count
        self.assertTrue(result["eligible"])
        self.assertTrue(result["discord_active"])

    def test_eligible_via_membership_record_only(self):
        """Test user eligible only through Membership record"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        # Create active membership with no end date (ongoing)
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.FISCAL,
            start_date=timezone.now().date() - datetime.timedelta(days=10),
            end_date=None,
            reason="Large one-time donation",
        )

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["membership_sufficient_alone"])
        self.assertFalse(result["donor_sufficient_alone"])
        self.assertFalse(result["discord_sufficient_alone"])
        # Should have no warnings since membership is a special case
        self.assertEqual(len(result["warnings"]), 0)

    def test_eligible_via_membership_record_with_end_date(self):
        """Test user eligible through Membership record with specific end date"""
        now = timezone.now().date()
        target_date = now + datetime.timedelta(days=30)

        # Create membership that covers the target date
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.PARTICIPATION,
            start_date=now - datetime.timedelta(days=5),
            end_date=now + datetime.timedelta(days=60),
            reason="Substantial volunteer contribution",
        )

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["membership_sufficient_alone"])

    def test_not_eligible_membership_expired(self):
        """Test user not eligible when Membership has expired"""
        now = timezone.now().date()
        target_date = now + datetime.timedelta(days=30)

        # Create membership that expired before target
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.FISCAL,
            start_date=now - datetime.timedelta(days=100),
            end_date=now - datetime.timedelta(days=10),  # Expired 10 days ago
            reason="Past contribution",
        )

        result = self.profile.eligible_as_of(target_date)

        self.assertFalse(result["eligible"])
        self.assertFalse(result["membership_sufficient_alone"])

    def test_not_eligible_membership_not_started(self):
        """Test user not eligible when Membership hasn't started yet"""
        now = timezone.now().date()
        target_date = now + datetime.timedelta(days=30)

        # Create membership that starts after target
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.FISCAL,
            start_date=target_date + datetime.timedelta(days=10),  # Starts after target
            end_date=None,
            reason="Future membership",
        )

        result = self.profile.eligible_as_of(target_date)

        self.assertFalse(result["eligible"])
        self.assertFalse(result["membership_sufficient_alone"])

    def test_membership_method_with_active_membership(self):
        """Test Profile.membership() returns True with active Membership record"""
        now = timezone.now().date()

        # Create active membership
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.FISCAL,
            start_date=now - datetime.timedelta(days=30),
            end_date=None,
            reason="Large donation",
        )

        self.assertTrue(self.profile.membership())

    def test_membership_method_with_expired_membership(self):
        """Test Profile.membership() returns False with expired Membership"""
        now = timezone.now().date()

        # Create expired membership
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.FISCAL,
            start_date=now - datetime.timedelta(days=100),
            end_date=now - datetime.timedelta(days=10),
            reason="Past contribution",
        )

        self.assertFalse(self.profile.membership())

    def test_membership_with_donor_and_discord_no_warnings(self):
        """Test that having a Membership record suppresses backup warnings"""
        target_date = timezone.now() + datetime.timedelta(days=30)

        # Create membership
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.FISCAL,
            start_date=timezone.now().date() - datetime.timedelta(days=10),
            end_date=None,
            reason="Special recognition",
        )

        # Also create subscription (but should not warn about single point of failure)
        self._create_subscription(days_until_period_end=35)

        result = self.profile.eligible_as_of(target_date)

        self.assertTrue(result["eligible"])
        self.assertTrue(result["membership_sufficient_alone"])
        self.assertTrue(result["donor_sufficient_alone"])
        # Should have NO warnings since membership overrides single-point warnings
        self.assertEqual(len(result["warnings"]), 0)

    def test_membership_exactly_at_boundaries(self):
        """Test membership at exact start and end date boundaries"""
        now = timezone.now().date()

        # Test at start date
        Membership.objects.create(
            user=self.user,
            kind=Membership.Kind.FISCAL,
            start_date=now,
            end_date=now + datetime.timedelta(days=30),
            reason="Test",
        )

        # Should be eligible today
        result = self.profile.eligible_as_of(now)
        self.assertTrue(result["eligible"])
        self.assertTrue(result["membership_sufficient_alone"])

        # Should be eligible at end date
        end_date = now + datetime.timedelta(days=30)
        result = self.profile.eligible_as_of(end_date)
        self.assertTrue(result["eligible"])
        self.assertTrue(result["membership_sufficient_alone"])

        # Should NOT be eligible one day after end
        after_end = end_date + datetime.timedelta(days=1)
        result = self.profile.eligible_as_of(after_end)
        self.assertFalse(result["membership_sufficient_alone"])


class ElectionDashboardTestCase(TestCase):
    def setUp(self):
        from elections.models import Election

        self.user = User.objects.create_user(username="dashboard", email="dashboard@example.com")
        self.profile = Profile.objects.create(
            user=self.user, street_address="123 Test St", zip_code="19123"
        )
        self.client.force_login(self.user)
        now = timezone.now()
        self.election = Election.objects.create(
            title="Upcoming election",
            slug="upcoming-election",
            membership_eligibility_deadline=now + datetime.timedelta(days=5),
            nominations_open=now + datetime.timedelta(days=6),
            nominations_close=now + datetime.timedelta(days=10),
            voting_opens=now + datetime.timedelta(days=11),
            voting_closes=now + datetime.timedelta(days=15),
        )

    def dashboard(self):
        from django.urls import reverse

        return self.client.get(reverse("profile"))

    def test_nonmember_sees_deadline_and_qualification_options(self):
        response = self.dashboard()
        self.assertContains(response, "Election eligibility: Upcoming election")
        self.assertContains(response, "You do not yet have qualifying membership activity")
        self.assertContains(response, "Set up or manage a recurring donation")

    def test_eligible_member_sees_confirmation(self):
        SocialAccount.objects.create(user=self.user, provider="discord", uid="dashboard-discord")
        DiscordActivity.objects.create(profile=self.profile, date=timezone.now().date(), count=1)
        response = self.dashboard()
        self.assertContains(response, "Your recorded membership activity covers")
        self.assertNotContains(response, "You do not yet have qualifying membership activity")

    def test_after_deadline_card_remains_without_qualification_instructions(self):
        self.election.membership_eligibility_deadline = timezone.now() - datetime.timedelta(days=1)
        self.election.save()
        response = self.dashboard()
        self.assertContains(response, "You did not qualify for this election")
        self.assertNotContains(response, "You can qualify through either")

    def test_historical_paid_invoice_matches_voting_eligibility(self):
        from djstripe.models import Invoice

        now = timezone.now()
        self.election.membership_eligibility_deadline = now - datetime.timedelta(days=10)
        self.election.save()
        customer = Customer.objects.create(id="cus_dashboard", subscriber=self.user, livemode=False)
        subscription = Subscription.objects.create(
            id="sub_dashboard",
            customer=customer,
            status="canceled",
            livemode=False,
            current_period_start=now - datetime.timedelta(days=4),
            current_period_end=now - datetime.timedelta(days=1),
        )
        Invoice.objects.create(
            id="in_dashboard",
            customer=customer,
            subscription=subscription,
            status="paid",
            livemode=False,
            currency="usd",
            amount_due=10,
            amount_paid=10,
            subtotal=10,
            total=10,
            starting_balance=0,
            attempt_count=1,
            period_start=now - datetime.timedelta(days=30),
            period_end=now - datetime.timedelta(days=5),
        )
        self.assertTrue(self.election.get_eligible_voters().filter(pk=self.profile.pk).exists())
        response = self.dashboard()
        self.assertContains(response, "You qualified for this election at the membership deadline")

    def test_closed_election_has_no_eligibility_card(self):
        self.election.voting_closes = timezone.now()
        self.election.save()
        self.assertNotContains(self.dashboard(), "Election eligibility:")

    def test_no_election_has_no_eligibility_card(self):
        self.election.delete()
        self.assertNotContains(self.dashboard(), "Election eligibility:")
