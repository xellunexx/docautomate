# UI text audit – 2026-11-29

Every label, hover text (title=) and help text checked against what the code does. Source: read-only code audit
(templates followed to their routes and JS), spot-checked by hand for the items marked ✔. This is the checklist for
the fix round; tick items as they are fixed.

## Facts behind several wrong texts

- A ✔ Reading Airtable (every 300 s when AIRTABLE_TOKEN is set, or the button) changes data HERE: fields changed only
  in Airtable incl. Статус (status history "Airtable"), new workers, employers, positions. Not in „История на промените“.
- B ✔ A deleted worker who is in Airtable comes back on the next read (sync_state row left behind; airtable_sync.py:222).
- C The live server is a Linux VM: texts about „този компютър“, „черният прозорец“, „.bat“, „компютъра в офиса“ are stale.
- D ✔ Profile „Генерирай документи“ first overwrites the case's employer and position with the profile's (no history),
  or creates a case with default terms (app.py:748-755). Case page „Генерирай PDF“ uses the case as saved.
- E A template that is only the position's text (Обосновка, ДХ) is SKIPPED when the text is empty, not printed empty.

## Wrong (text says something the code does not do)

- base.html brand hover „Начална страница: преглед и бърз старт“ → it is the Табло.
- board.html, candidate.html:99, schedule status select: „статусът се сменя само ръчно“ → also from Airtable (A);
  the grid select saves at once, without the „Следваща стъпка“ checks.
- candidate.html passport scan „за разчитане и справка“: never read again; not the attachment the process checks.
- candidate.html „Копирай като нов случай“, case_view/cases „Копирай като нов“: „Създава“ → only opens a pre-filled form.
- schedule.html search box ✔: misses input values, matches every status/visa/user (JS bug).
- employer.html:49-50, case_edit.html:38, case_view.html:16 „обосновката/ДХ излизат празни“ → not generated (E).
- forms.py employer phone/e-mail „Заявление“ → used in no template (Заявлението uses „Консултант“).
- position.html AI buttons „4/5 абзаца … търсене на български персонал“ ✔ → 3/4, the recruitment point only with the checkbox.
- position.html „ДХ – има текст“ when only the purpose is filled → the process needs the duties.
- candidates/position/candidate JS „черният прозорец“, ai_text „start.bat“, import „.bat / командния ред“, portal pages
  „компютъра в офиса“, „start-synchro.bat“, „на този компютър“ (files, PDF) → server wording.
- reports.html „същото съдържание, което се праща по имейл“ → e-mails ignore the filters, have only 3 of the reports.
- mail_settings readiness text and base_url help (127.0.0.1 / Cloudflare) → wrong for the VM.
- users.html „само супер юзърът трие записи“ → any user can delete attached files.
- forms.py passport_no „Всички документи“ → not in ДХ or the working-conditions declaration.
- „Още полета за Заявлението (… телефон …)“ → the worker's phone is in no template.

## Missing consequences

- „▶ Пусни процеса“ / „▶ Пусни“: changes status (several steps), writes AI texts INTO THE POSITION (shared by all its
  workers), may generate twice, stops at manual steps too; no confirmation.
- „Запиши графика“: also saves Отговорник, Контакт, Входящ номер; status set directly; an inactive responsible user is cleared.
- „Генерирай документи“ (profile): fact D; the count includes skipped templates.
- „Изтрий работника“: also deletes cases, generated documents, files; comes back from Airtable (B).
- „Изтрий работодателя“: also deletes its positions (обосновка, ДХ) and company files.
- employer „махни“ address: workers with that address lose it on their next profile save.
- „Зареди текстовете“ (position): copies ALL fields incl. name, НКПД, place of work; reload loses typing.
- „Разчети…“ (MRZ): overwrites filled fields; PDF = first page only. Place of birth is not read either.
- „⟳ Прочети от Airtable“: writes here; runs by itself every 5 min.
- Excel/PDF export: fixed 18 columns; ignores the search box and hidden columns.
- „Изтрий случая“: super user only (others get 403) – button shown to everyone; not in history.
- Case form: salary / notification e-mail / reg. no. and date fall back to worker / Консултант / grid when empty.
- case_types „Срок на пребиваване“: the hidden key linking Тип виза → вид случай (must match exactly).
- countries: iso3 drives the template country rule; aliases used for import/Airtable/MRZ matching. COUNTRY help never shown.
- Synchro → : the choice is remembered on this device.
- Upload limit 30 MB, error page is English.
- users „Активен“: unticked = cannot log in.
- dashboard status links, днес/Седмица/Месец: drop the other filters.

## English / mixed language

„Assigned“ (dashboard, filters, schedule, export header, reports, mails, setup, users, error message),
„Addition info“ (profile, schedule), „Application form“ (schedule column), „Save as PDF“, raw field names in
История (name_cyr, employer_id), raw SQLite/Jinja error texts, no Bulgarian 404/413/500 pages.

## Inconsistent words (one term each)

работник (not кандидат) · Отговорник (Assigned) · Работодател / Длъжност (grid copies Airtable's Фирма / Позиция –
explain in hover) · Страна на произход · бланка = Word template, документи = output, комплект = one generation,
one button „Генерирай документи“ · Срок на пребиваване · Получено разрешение (Миграция) · Регистрация Миграция ·
Входящ номер · Табло · разлики / четене от Airtable · Консултант · case field „Статус“ ≠ worker status (rename) ·
Изчислени данни (Addition info).

## Dead

home.html (no route renders it); forms.py COUNTRY help texts (never displayed).

## Behaviour bugs found on the way (not text)

1. ✔ Deleted worker comes back from Airtable (B).
2. ✔ Справки search misses typed values / matches every status.
3. „Изтрий случая“ shown to users who get 403.
4. Справки filter „Покажи“ resets „Без групиране“; dashboard „Покажи“ hides the ‹ днес › arrows.
5. No Bulgarian error pages (404, 413 over 30 MB, 500).
6. Removing an employer address silently clears it from workers on their next save.
7. Saving a profile whose responsible user is inactive clears the responsible user.
8. Profile „Генерирай документи“ changes the case without a history entry (D).
9. Mail settings on the VM: base_url and time zone not verified.
