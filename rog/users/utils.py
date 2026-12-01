from datetime import timedelta

from users.models import Membership, User
from home.models import Workshop
from django.utils import timezone

from users.prima_api import PrimaApi


def set_names_to_prima_users():
    prima_api = PrimaApi()
    users = User.objects.filter(prima_id__isnull=False).exclude(
        first_name="", last_name=""
    )
    for user in users:
        data, msg = prima_api.readUsers(user_id=user.prima_id)
        if not "user" in data.keys():
            continue
        if not "@UsrName" in data["user"].keys():
            prima_api.updateUserName(
                user_id=user.prima_id,
                name=user.first_name,
                last_name=user.last_name,
            )


def export_active_members_to_csv():
    active_memberships = Membership.objects.filter(
        valid_to__gte=timezone.now(),
        active=True,
    )

    with open("members.csv", "w") as f:
        for active_membership in active_memberships:
            user = active_membership.user
            f.write(f"{user.first_name},{user.last_name},{user.email}\n")


def count_prima_users_without_names():
    prima_api = PrimaApi()
    i = 0
    users = User.objects.filter(prima_id__isnull=False).exclude(
        first_name="", last_name=""
    )
    for user in users:
        data, msg = prima_api.readUsers(user_id=user.prima_id)
        if not "user" in data.keys():
            continue
        if not "@UsrName" in data["user"].keys():
            i += 1
            continue
        if not (data["user"]["@UsrName"] or data["user"]["@UsrName"]):
            i += 1

    print(users.count(), i)


def flatten_dict(d, parent_key="", sep="."):
    items = []
    for k, v in d.items():
        new_key = f"{parent_key}{sep}{k}" if parent_key else k
        if isinstance(v, dict):
            items.extend(flatten_dict(v, new_key, sep=sep).items())
        elif isinstance(v, list):
            for i, item in enumerate(v):
                if isinstance(item, dict):
                    items.extend(flatten_dict(item, f"{new_key}.{i}", sep=sep).items())
                else:
                    items.append((f"{new_key}.{i}", item))
        else:
            items.append((new_key, v))
    return dict(items)


def count_active_members_between_dates(start_date, end_date):
    return (
        Membership.objects.filter(
            valid_from__lte=end_date, valid_to__gte=start_date, active=True, type=2
        )
        .distinct("user")
        .count()
    )


def count_memberships_active_all_time_between_dates(start_date, end_date):
    return (
        Membership.objects.filter(
            valid_from__lte=start_date, valid_to__gte=end_date, active=True, type=2
        )
        .distinct("user")
        .count()
    )


def _memberships_cover_full_range(
    intervals, start_date, end_date, max_gap=timedelta(0)
):
    # intervals must be sorted by valid_from; gaps up to max_gap between consecutive memberships are tolerated
    covered_until = start_date
    for valid_from, valid_to in intervals:
        if valid_from > covered_until + max_gap:
            return False
        covered_until = max(covered_until, valid_to)
        if covered_until >= end_date:
            return True
    return covered_until >= end_date


def count_users_with_membership_covering_dates(
    start_date, end_date, max_gap=timedelta(0)
):
    # counts users whose memberships, possibly chained one after another, cover the whole period
    # max_gap allows tolerating a short gap (e.g. timedelta(days=1)) between consecutive memberships
    if timezone.is_naive(start_date):
        start_date = timezone.make_aware(start_date)
    if timezone.is_naive(end_date):
        end_date = timezone.make_aware(end_date)

    user_ids = (
        Membership.objects.filter(
            valid_from__lte=end_date, valid_to__gte=start_date, active=True, type=2
        )
        .values_list("user_id", flat=True)
        .distinct()
    )

    count = 0
    for user_id in user_ids:
        intervals = (
            Membership.objects.filter(
                user_id=user_id,
                valid_from__lte=end_date,
                valid_to__gte=start_date,
                active=True,
                type=2,
            )
            .order_by("valid_from")
            .values_list("valid_from", "valid_to")
        )

        if _memberships_cover_full_range(intervals, start_date, end_date, max_gap):
            count += 1

    return count


def export_failed_prima_attended_workshops():
    not_in_prima_users = []
    prima_api = PrimaApi()
    uu = User.objects.filter(workshops_attended__isnull=False)
    u_count = uu.count()
    c_count = 0
    for u in uu:
        prima_count = 0
        not_in_prime_count = 0
        data = prima_api.readUserGroups(user_id=u.prima_id)
        if not data:
            not_in_prima_users.append(
                {
                    "user_id": u.id,
                    "not_in_prime_count": 0,
                    "prima_users_list": [],
                    "rog_list": [int(w.prima_id) for w in u.workshops_attended.all()],
                }
            )
            continue
        try:
            users_list = data[0]["UsersList"]
        except Exception as e:
            not_in_prima_users.append(
                {
                    "user_id": u.id,
                    "not_in_prime_count": 0,
                    "prima_users_list": [],
                    "rog_list": [int(w.prima_id) for w in u.workshops_attended.all()],
                }
            )
            continue
        if isinstance(users_list, dict):
            users_list = [users_list]

        groups_ids = [
            int(user["@LstID"])
            for user in users_list
            if user["@LstID"] not in [100, 101, 102]
        ]
        workshops_ids = [int(w.prima_id) for w in u.workshops_attended.all()]
        for w in u.workshops_attended.all():
            if int(w.prima_id) in groups_ids:
                prima_count += 1
            else:
                not_in_prime_count += 1
        print(
            f"User {u.id} attended {prima_count} workshops in prima and {not_in_prime_count} workshops not in prima."
        )
        c_count += 1
        print(f"Progress: {c_count}/{u_count}")
        if not_in_prime_count > 0:
            not_in_prima_users.append(
                {
                    "user_id": u.id,
                    "not_in_prime_count": not_in_prime_count,
                    "prima_users_list": groups_ids,
                    "rog_list": workshops_ids,
                }
            )
    return not_in_prima_users


def summarize_not_in_prima_user(data):
    user = User.objects.get(id=data["user_id"])
    workshop_ids = data["rog_list"]
    print("Users selected workshop:")
    print(Workshop.objects.filter(prima_id__in=workshop_ids))
    print("Users selected workshops in prima:")
    prima_workshop_ids = data["prima_users_list"]
    print(Workshop.objects.filter(prima_id__in=prima_workshop_ids))
    for i in user.payments.all():
        print(i.created_at, i.payment_plans.all()[0].plan_name)
    print("-------------------")


def save_missiong_attendance_to_prima(data):
    prima_api = PrimaApi()
    for i in data:
        user = User.objects.get(id=i["user_id"])
        workshop_ids = i["rog_list"]
        if not user.prima_id:
            data, message = prima_api.createUser(
                user.email, user.first_name, user.last_name
            )
            if data:
                prima_id = data["UsrID"]
                user.prima_id = prima_id
                user.save()
            else:
                print()
                print(f"!!!!!! Failed to create prima user for {user.id}: {message}")
                print()
                continue
        prima_ids = i["prima_users_list"]
        print(f"Processing user {user.prima_id}")
        print(f"workshop_ids: {workshop_ids}, prima_ids: {prima_ids}")
        ids_to_add = set(workshop_ids) - set(prima_ids)
        for w_id in ids_to_add:
            data, message = prima_api.addUserToGroup(user.prima_id, w_id)
            print(f"Added user {user.id} to workshop {w_id}")
        print("----")
