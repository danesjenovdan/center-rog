from django.db import models
from django.conf import settings
from django.db.models import Q
from django.contrib.auth.models import AbstractUser
from django.contrib.auth.base_user import BaseUserManager
from django.utils.translation import gettext_lazy as _
from django.utils import timezone

from wagtail.models import Orderable
from wagtail.admin.panels import FieldPanel, InlinePanel, MultiFieldPanel, Panel

from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel

from wagtail.fields import RichTextField, StreamField
from wagtail.images.blocks import ImageChooserBlock
from wagtailautocomplete.edit_handlers import AutocompletePanel

from home.models import Workshop
from payments.models import Plan, PaymentPlanEvent, PaymentItemType
from payments.pantheon import create_subject
from payments.utils import create_prima_user_if_not_exists
from behaviours.models import Timestampable


from datetime import datetime
import random
import uuid
import re
import sentry_sdk
from users.prima_api import PrimaApi

prima_api = PrimaApi()


class MembershipType(ClusterableModel):
    name = models.TextField(verbose_name=_("Ime članstva"))
    plan = models.ForeignKey(
        Plan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("Plačilni paket"),
    )

    def __str__(self):
        return self.name

    @property
    def price(self):
        if self.plan:
            return self.plan.price
        return 0

    panels = [
        FieldPanel("name"),
        FieldPanel("plan"),
        InlinePanel("related_specifications", label=_("Bonitete")),
    ]

    class Meta:
        verbose_name = _("Tip članstva")
        verbose_name_plural = _("Uporabniki - tipi članstev")


class MembershipTypeSpecification(Orderable):
    name = models.TextField(verbose_name=_("Boniteta"))
    membership_type = ParentalKey(
        MembershipType, on_delete=models.CASCADE, related_name="related_specifications"
    )

    def __str__(self):
        return self.name

    panels = [
        FieldPanel("name"),
    ]

    class Meta(Orderable.Meta):
        verbose_name = _("Boniteta članstva")
        verbose_name_plural = _("Bonitete članstva")


class Membership(Timestampable):
    type = models.ForeignKey(
        MembershipType, on_delete=models.CASCADE, null=True, blank=True
    )
    user = models.ForeignKey(
        "User",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="memberships",
    )
    valid_from = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    valid_to = models.DateTimeField(
        help_text=_("When the plan expires"), null=True, blank=True
    )
    active = models.BooleanField(default=False)

    notification_30_sent = models.BooleanField(default=False)
    notification_7_sent = models.BooleanField(default=False)
    notification_1_sent = models.BooleanField(default=False)
    extended_by = models.ForeignKey(
        Plan, on_delete=models.SET_NULL, null=True, blank=True
    )

    def __str__(self):
        return f"{self.type} ({self.active}): {self.valid_from} - {self.valid_to}"


class UserWorkshop(models.Model):
    user = models.ForeignKey(
        "User",
        on_delete=models.CASCADE,
        verbose_name=_("Uporabnik"),
    )
    workshop = models.ForeignKey(
        Workshop,
        on_delete=models.CASCADE,
        verbose_name=_("Usposabljanje"),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Dodano"),
    )

    class Meta:
        unique_together = ("user", "workshop")
        verbose_name = _("Uporabnik - usposabljanje")
        verbose_name_plural = _("Uporabniki - usposabljanja")

    def __str__(self):
        return f"{self.user} - {self.workshop}"


class UserInterest(models.Model):
    name = models.TextField(verbose_name=_("Ime kategorije"))

    def __str__(self):
        return self.name

    panels = [
        FieldPanel("name"),
    ]

    class Meta:
        verbose_name = _("Kategorija zanimanj uporabnikov")
        verbose_name_plural = _("Uporabniki - kategorije zanimanj")


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        """
        Creates and saves a User with the given email and password.
        """

        if not email:
            raise ValueError("Users must have an email address")

        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password, **extra_fields):
        """
        Creates and saves a superuser with the given email and password.
        """

        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self._create_user(email, password, **extra_fields)


class User(AbstractUser, Timestampable):
    username = None
    email = models.EmailField(unique=True, verbose_name="elektronski naslov")
    email_confirmed = models.BooleanField(
        default=False, verbose_name="e-pošta je potrjena?"
    )
    allow_marketing = models.BooleanField(
        default=False, verbose_name="Allow e-mail marketning?"
    )
    prima_id = models.IntegerField(null=True, blank=True, verbose_name="Prima ID")
    address_1 = models.CharField(max_length=200, blank=True, verbose_name="Naslov 1")
    address_2 = models.CharField(max_length=200, blank=True, verbose_name="Naslov 2")
    legal_person_receipt = models.BooleanField(
        default=False, verbose_name="Račun za pravno osebo"
    )
    legal_person_name = models.CharField(
        max_length=200, blank=True, verbose_name="Naziv pravne osebe"
    )
    legal_person_address_1 = models.CharField(
        max_length=200, blank=True, verbose_name="Naslov 1"
    )
    legal_person_address_2 = models.CharField(
        max_length=200, blank=True, verbose_name="Naslov 2"
    )
    legal_person_tax_number = models.CharField(
        max_length=200, blank=True, verbose_name="Davčna številka"
    )
    legal_person_vat = models.BooleanField(
        default=False, verbose_name="Zavezanec za DDV"
    )
    public_profile = models.BooleanField(
        default=False, verbose_name="Profil naj bo javno viden"
    )
    public_username = models.CharField(
        max_length=20, blank=True, verbose_name="Uporabniško ime"
    )
    description = models.CharField(max_length=600, blank=True, verbose_name="Opis")
    link_1 = models.URLField(blank=True, verbose_name="Povezava do spletne strani")
    link_2 = models.URLField(blank=True, verbose_name="Povezava do spletne strani")
    link_3 = models.URLField(blank=True, verbose_name="Povezava do spletne strani")
    contact = models.EmailField(blank=True, verbose_name="Kontakt")
    birth_date = models.DateField(verbose_name="Datum rojstva", null=True)
    gender = models.CharField(
        max_length=1,
        blank=True,
        choices=(("F", "ženski"), ("M", "moški"), ("O", "drugo")),
        verbose_name="Spol",
    )
    gender_other = models.CharField(
        max_length=200, blank=True, verbose_name="Spol (drugo)"
    )
    # categories
    interests = models.ManyToManyField(UserInterest, verbose_name="Kategorije zanimanj")
    # images
    workshops_attended = models.ManyToManyField(
        Workshop,
        through="UserWorkshop",
        verbose_name="Opravljena usposabljanja",
    )
    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    gallery = StreamField(
        [("image", ImageChooserBlock())],
        blank=True,
        default=[],
        max_num=10,
        verbose_name=_("Galerija"),
    )
    saved_in_pantheon = models.BooleanField(
        default=False, help_text=_("Ali je oseba že shranjena v Pantheonu?")
    )
    prima_group_id = models.CharField(
        max_length=10,
        null=True,
        blank=True,
        verbose_name="Group ID which is assigned in Prima",
    )
    organization = models.ForeignKey(
        "Organization",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users",
        verbose_name=_("Organizacija"),
    )

    objects = UserManager()

    autocomplete_search_field = "email"

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    @property
    def membership(self):
        membership = self.get_last_active_membership()
        if membership:
            return membership
        else:
            now = timezone.now()
            return self.memberships.filter(
                Q(valid_to__gte=now) | Q(valid_to=None),
                valid_from__lte=now,
                active=True,
            ).first()

    @property
    def most_recent_membership_is_billable(self):
        last_membership = self.memberships.last()
        return last_membership.active == False and last_membership.type.price > 0

    @property
    def get_last_active_subscription_payment_plan(self):
        return self.payments.all().get_last_active_subscription_payment_plan()

    def has_active_valid_membership(self):
        now = timezone.now()
        memberships = self.memberships.filter(
            Q(valid_to__gte=now) | Q(valid_to=None),
            valid_from__lte=now,
            active=True,
            type__plan__price__gt=0,
        )
        return memberships.exists()

    def has_active_plan(self, plan):
        return self.payments.all().has_active_plan(plan)

    def get_last_active_membership(self):
        membership = self.memberships.filter(active=True)
        if membership:
            return membership.latest("valid_to")
        return None

    def get_unused_subscriptions(self):
        return PaymentPlanEvent.objects.filter(
            valid_from__isnull=True,
            payment__user=self,
            payment__successed_at__isnull=False,
            payment_item_type=PaymentItemType.UPORABNINA,
        )

    def get_valid_tokens(self):
        return self.payments.all().get_valid_tokens()

    def get_available_workshops(self):
        return self.payments.all().get_available_workshops()

    def get_pantheon_subject_id(self):
        return str(self.uuid).replace("-", "")[:30]

    def is_eligible_to_discount(self):
        # user is eligible to discount if he is younger than 26 and older than 65
        now = datetime.now()
        try:
            lower_limit = now.replace(year=now.year - 26)
            upper_limit = now.replace(year=now.year - 65)
        except ValueError:
            # workaround for leap years
            lower_limit = now.replace(year=now.year - 26, day=28)
            upper_limit = now.replace(year=now.year - 65, day=28)

        if self.birth_date == None:
            return False
        return not (lower_limit.date() > self.birth_date > upper_limit.date())

    def random_color(self):
        return random.choice(settings.COLOR_SCHEMES)[0]

    def get_post(self):
        all_addresses = f"{self.address_1} {self.address_2} {self.legal_person_address_1} {self.legal_person_address_2}"
        print(all_addresses)
        maybe_post = re.search(r"\s\d{4}\s", all_addresses)
        if maybe_post:
            return maybe_post.group().strip()
        return None

    def save(self, *args, **kwargs):
        if self.first_name and not self.saved_in_pantheon:
            super().save(*args, **kwargs)
            try:
                response = create_subject(self)
                if response and response.status_code == 200:
                    self.saved_in_pantheon = True
                    super().save(*args, **kwargs)
                elif response and response.status_code == 500:
                    if (
                        response.json()
                        .get("Message", "")
                        .startswith("subject already exists")
                    ):
                        self.saved_in_pantheon = True
                        super().save(*args, **kwargs)
                elif response:
                    print(self.id, response.json())
                else:
                    print(self.id)
            except Exception as e:
                sentry_sdk.capture_exception(e)
        else:
            super().save(*args, **kwargs)

    def autocomplete_label(self):
        return self.email

    def set_prima_valid_to(self, timestamp):
        prima_api.setPrimaDates(
            self.prima_id,
            datetime.now(),
            timestamp,
        )

    def on_organization_changed(self, old_organization, new_organization):
        """
        This method is called when the user's organization is changed.
        It updates the user's organization in Prima and adds the owner's tokens to the user's balance if necessary
        """
        if old_organization == new_organization:
            return
        create_prima_user_if_not_exists(self, None)
        if new_organization:
            owner = new_organization.owner
            if owner != self:
                # if user is not owner of the organization, we need to add owners tokens to the user
                self.refresh_from_db()
                data, message = prima_api.readUserBalances(owner.prima_id)
                balances = data.get("balance", [])
                
                # Update the user's balance with the owner's tokens for each wallet
                for balance in balances:
                    wallet_id = balance.get("@WltID")
                    tokens = balance.get("@WltBlcBalance", "0")
                    prima_api.addTokensToUserBalance(self.prima_id, tokens, wallet_id=wallet_id, mode="blc")
            print("Updating user organization in Prima")
            prima_api.updateUserCompany(self.prima_id, f"organization_{new_organization.id}" if new_organization else "")
        if old_organization and not new_organization:
            """
            When user is removed from organization, we need to remove all tokens from the user and update the organization in Prima
            """
            print("Removing user organization in Prima")
            prima_api.updateUserCompany(self.prima_id, "")
            data, message = prima_api.readUserBalances(self.prima_id)
            balances = data.get("balance", [])
            for balance in balances:
                wallet_id = balance.get("@WltID")
                prima_api.addTokensToUserBalance(self.prima_id, "0", wallet_id=wallet_id, mode="blc")



class BookingToken(models.Model):
    email = models.EmailField(unique=True)
    token = models.CharField(max_length=100)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.email} - {self.token}"


class ConfirmEmail(Timestampable):
    user = models.ForeignKey(
        User,
        verbose_name=_("User"),
        related_name="confirm_emails",
        on_delete=models.CASCADE,
    )
    key = models.CharField(_("key"), max_length=50)

    class Meta:
        verbose_name = _("Confirm email")
        verbose_name_plural = _("Confirm emails")


class OrganizationMembersPanel(Panel):
    class BoundPanel(Panel.BoundPanel):
        template_name = "users/panels/organization_members_panel.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            if self.instance and self.instance.pk:
                context["members"] = self.instance.users.all().order_by("email")
            else:
                context["members"] = []
            return context


class Organization(models.Model):
    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="organizations",
        verbose_name=_("Vodja organizacije"),
    )
    name = models.CharField(max_length=200, verbose_name=_("Naziv organizacije"))
    address_1 = models.CharField(max_length=200, blank=True, verbose_name=_("Naslov 1"))
    address_2 = models.CharField(max_length=200, blank=True, verbose_name=_("Naslov 2"))
    tax_number = models.CharField(
        max_length=200, blank=True, verbose_name=_("Davčna številka")
    )
    package_valid_to = models.DateField(
        help_text=_("When the plan expires"), null=True, blank=True
    )
    vat = models.BooleanField(default=False, verbose_name=_("Zavezanec za DDV"))

    def __str__(self):
        return self.name

    panels = [
        FieldPanel("name"),
        FieldPanel("address_1"),
        FieldPanel("address_2"),
        FieldPanel("tax_number"),
        FieldPanel("vat"),
        FieldPanel("package_valid_to"),
        AutocompletePanel("owner"),
        OrganizationMembersPanel(),
    ]

    class Meta:
        verbose_name = _("Organizacija")
        verbose_name_plural = _("Organizacije")
