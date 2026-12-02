# AI_user_yoriqnoma

Bu vosita sayt yoki veb-tizimni o'zi o'rganadi va **foydalanuvchilar uchun rasmli yo'riqnoma**
yozadi. Yo'riqnoma o'zbek tilida, qadamma-qadam, har bir vazifa rasmi bilan bo'ladi.

- **Har bir rol uchun alohida yo'riqnoma:** oddiy foydalanuvchi, menejer, sotuvchi va h.k.
  Administrator va saytni boshqaradigan rollar uchun yozilmaydi.
- **Natija:** HTML, PDF, Word (DOCX) va PowerPoint (PPTX). Qo'shimcha: interaktiv tur va GIF.
- **Lokal dasturda hammasi kompyuteringizda:** matnni Ollama modeli (`gemma4:26b`) yozadi.
  Internet kerak emas.
- **Boshqa odamlarning ma'lumotlari chiqmaydi:** ism, telefon, email kabi qiymatlar rasm va matnda
  to'qima qiymatlarga almashtiriladi.

## Ikki dastur

| Papka | Dastur | Qayerda ishlaydi | Matnni kim yozadi |
|---|---|---|---|
| [`local/`](local/) | **Lokal dastur** (Django + Huey) | O'z kompyuteringiz yoki serveringiz, faqat `127.0.0.1` | Ollama |
| [`server/`](server/) | **Server dastur** (Django + DRF + Celery) | Onlayn server, Docker | Claude API |

Ikki dastur bir-biriga ulanmaydi. Lokal dastur yaratgan `blueprint.json` yoki `bundle.zip` faylini
serverga **odam o'zi yuklaydi**.

Hujjatlar: [texnik topshiriq](docs/TZ.md) · [arxitektura](docs/ARCHITECTURE.md) ·
[vazifalar](docs/TASKS.md) · [serverga o'rnatish](docs/DEPLOY.md)

## Tez boshlash

| Sizda nima bor | Nima qilasiz |
|---|---|
| Windows, internet bor | `local/startup.bat` ni ikki marta bosing |
| Windows, internet yo'q | [ISHLATISH.txt](ISHLATISH.txt) bo'yicha `packets` papkasi bilan o'rnating |
| Ubuntu 22.04+ server, internet yo'q | `Ubuntulinux` papkasi: bir marta `bash yuklash.sh`, keyin har safar `bash start.sh` |
| Onlayn server, Claude API | [Server dastur](#server-dastur) bo'limi |

Dastur `http://127.0.0.1:8765` da ochiladi.

## Lokal dastur

### Windows'da

`local/startup.bat` hammasini o'zi qiladi:

1. `uv` ni topadi; bo'lmasa, ruxsat so'rab o'rnatadi. Python 3.12 ni `uv` o'zi yuklaydi.
2. Kutubxonalarni va Chromium brauzerini o'rnatadi (birinchi safar internet kerak).
3. Ollama ishlamayotgan bo'lsa, uni ishga tushiradi. Ollama va modelni oldindan o'rnatasiz:
   `ollama pull gemma4:26b`.
4. Dasturni va brauzerni ochadi. To'xtatish: oynada `Ctrl+C`.

Terminal orqali (Windows yoki Linux):

```bash
cd local
uv sync
uv run playwright install chromium         # Linux'da: playwright install --with-deps chromium
uv run yoriqnoma-local                     # http://127.0.0.1:8765
```

### Ubuntu serverda, internetsiz

`Ubuntulinux` papkasida kerakli hamma narsa bor: Python, kutubxonalar, brauzer, shriftlar, Ollama
va model (jami 20 GB). `sudo` kerak emas, tizimga hech narsa yozilmaydi.

1. Papkani serverga ko'chiring.
2. Birinchi safar: `bash yuklash.sh`
3. Har safar: `bash start.sh`

Talab: 64-bitli Ubuntu 22.04 yoki yangirog'i, NVIDIA drayveri, yana 12 GB bo'sh joy. Toza Ubuntu
22.04, 24.04 va 26.04 da internet o'chirilgan holda sinalgan.

Papkani model va Ollama'siz (0,4 GB) ko'chirib, ularni (20 GB) serverning o'zida internetdan yuklash
ham mumkin: `bash model_yuklash.sh`. Bu bitta fayl o'zi yetarli, uzilib qolsa davom ettiradi.

Dastur faqat serverning o'zida ochiladi. O'z kompyuteringizdan kirish:

```bash
ssh -L 8765:127.0.0.1:8765 USER@SERVER_IP
```

GitHub'dagi [Ubuntulinux](Ubuntulinux/) papkasida dastur kodi va skriptlar bor, `packets` ichidagi
katta fayllar yo'q: ularning [ro'yxati](Ubuntulinux/packets/ROYXAT.txt) turadi. Serverga papkani
`packets` to'liq turgan kompyuterdan ko'chiring. Kod o'zgarsa, papkani `python local/ubuntu/yigish.py`
yangilaydi. Qisqa ko'rsatma: [OQING.txt](Ubuntulinux/OQING.txt).

### Internetdan uzish

Har sahifaning tepasida **«Internetdan uzish»** belgisi bor. Dasturga har kirganda
u belgilangan bo'ladi:

- dastur faqat shu kompyuter va ichki tarmoqdagi saytlarga ulanadi;
- internetdagi sayt uchun yo'riqnoma kerak bo'lsa, belgini olib tashlaysiz.

Brauzersiz (terminal, CI) ishlatganda internetni `var/internet.on` nomli bo'sh fayl ochadi.

### To'rt rejim

«Yangi loyiha» formasida «Sizda nima bor?» savoliga javob berasiz:

| Rejim | Nima kiritasiz | Test akkauntlar |
|---|---|---|
| 1. Sayt linki + admin login | sayt manzili, admin login va paroli | vosita admin panelida o'zi yaratadi va ish oxirida o'chiradi |
| 2. Sayt linki + bitta rolning login va paroli | sayt manzili, rol nomi, shu rol egasining login va paroli | siz bergan akkaunt; formalar to'ldiriladi, lekin yuborilmaydi, saytda hech narsa o'zgarmaydi |
| 3. Kod + sayt linki | kod papkasi yo'li, sayt manzili | o'zi ro'yxatdan o'tadi yoki siz berasiz |
| 4. Kod + sayt linki + admin login | kod papkasi yo'li, sayt manzili, admin login va paroli | vosita admin panelida o'zi yaratadi va ish oxirida o'chiradi |

- 1- va 2-rejimda kod kerak emas: vosita saytga kirib, barcha havolalarni o'zi ko'rib chiqadi. Shu
  saytning bir nechta kirish sahifasini vergul bilan yozsa bo'ladi.
- Sayt kirish uchun boshqa domenga o'tsa (SSO), o'sha domenni formada yozasiz.
- O'chirish, bekor qilish va to'lov kabi amallar faqat tasdiqlash oynasigacha bajariladi.
- Admin login faqat test foydalanuvchilar uchun: admin sahifalari rasmga olinmaydi, sozlamalar va
  boshqalarning yozuvlari o'zgartirilmaydi. O'chmay qolgan test foydalanuvchi ish sahifasida
  ko'rinadi («Tozalashni qayta urinish» yoki `manage.py cleanup --run <id>`).

### Ish tartibi

1. **«Yangi loyiha»**: rejimni tanlang va maydonlarni to'ldiring.
2. **«Tekshirish»** (3-rejimda «Skanerlash»): sayt yoki kod o'rganiladi. Tugagach sahifa o'zi
   yangilanadi.
3. **«Ko'rib chiqish»**: topilgan rollar, sahifalar va vazifalar. Keraksizini chiqarib tashlaysiz.
4. **«Ishga tushirish»**: rolni va natija turini tanlang.
5. Ish sahifasida jarayon jonli ko'rinadi. Tugagach fayllarni yuklab olasiz.

Natija turlari:

| Natija | Nima chiqadi |
|---|---|
| To'liq yo'riqnoma | HTML, PDF, DOCX, PPTX |
| Blueprint | `blueprint.json`, server dasturning A rejimi uchun (1- va 2-rejimda yo'q) |
| Bundle | `bundle.zip`, server dasturning A' rejimi uchun |

### Yo'riqnoma qanday bo'ladi

- Faqat rol haqiqatan qila oladigan va tekshirilgan vazifalar kiradi.
- **Bir xil vazifa bir marta yoziladi**, manzili yoki nomi boshqacha bo'lsa ham. Aniq dalil
  bo'lmasa, vazifalar birlashtirilmaydi.
- **Rasm faqat to'liq yuklangan sahifadan olinadi.**
- **Rasmda xiralashtirilgan joy yo'q:** shu login nimani ko'rsa, hammasi aniq turadi.
- Xato sahifalar (404, 403) kirmaydi. Chiqarib tashlangan har narsa sababi bilan
  `coverage_report.html` ga yoziladi.
- PDF ko'pi bilan 60 varoq, PPTX ko'pi bilan 100 slayd.

### Sinab ko'rish (demo_shop)

Repoda sinov sayti bor. Uni alohida terminalda ishga tushiring:

```bash
cd local
uv run demo-shop                           # http://127.0.0.1:8800
```

Keyin dasturda: «Yangi loyiha» → 2-rejim → manzil `http://127.0.0.1:8800`, rol nomi `Menejer`,
login `manager@demo.local`, parol `Manager12345` → «Tekshirish» → «Ishga tushirish» →
«To'liq yo'riqnoma». Bu akkaunt faqat sinov saytida bor.

### Terminal buyruqlari

```bash
uv run python manage.py <buyruq>    # scan | explore | write | render | run | bundle | account | cleanup
```

Masalan, kodi bor sayt uchun:

```bash
uv run python manage.py scan --path fixtures/demo_shop --base-url http://127.0.0.1:8800 --name demo_shop --mailbox fixtures/demo_shop/var/mail
uv run python manage.py run --project demo_shop --list-roles
uv run python manage.py run --project demo_shop --output full --role customer --formats html,pdf,docx,pptx
```

### Yangilash, interaktiv tur va GIF

- **Oldingi natija asosida yangilash:** tayyor ish sahifasidagi tugma (yoki
  `manage.py run ... --previous <ish raqami>`) saytni qayta o'rganadi va nima o'zgarganini
  `changelog.md` ga yozadi.
- **Qo'shimcha formatlar:** `tour` (Driver.js uchun interaktiv tur) va `gif` (har vazifa uchun).
- **CI namunasi:** [docs/ci/github-action.yml](docs/ci/github-action.yml). GPU va Ollama bor
  self-hosted runner kerak.

Dastur ma'lumotlari `local/var/` da (Ubuntu papkasida `malumotlar/` da) turadi: baza, kalitlar va
natijalar. Bu papka git'ga tushmaydi.

### Skaner qaysi loyihalarni o'qiydi

| Stek | Nimalar o'qiladi | Sinov loyihasi |
|---|---|---|
| FastAPI + React (Vite, React Router) | route'lar, `Depends` guard'lari, pydantic va JSX formalari, SQLAlchemy modellari, i18n JSON, Playwright E2E | `fixtures/demo_shop` |
| Express (Node.js) | `express()`/`Router()` va `app.use('/prefix', router)` zanjiri (`require`/`import` bo'ylab), middleware guard'lari (`requireAuth`, `requireRole('manager')`, `passport.authenticate`, loyihaning `req.user.role` tekshiruvlari), controller'lardagi status o'zgarishi va egalik, Mongoose/Sequelize modellari, EJS sahifalar | test ichidagi namunalar |
| Vue (Vue Router) | `createRouter` route'lari (`children`, lazy `import()`), `meta` guard'lari (`requiresAuth`, `roles`, `requiresAdmin`), `.vue` komponentlar: shablon formalari, `@submit`/`@click` handler'larining API so'rovlari, `router-link` | test ichidagi namunalar |
| Next.js | `pages/` va `app/` router'lari (route group, `[id]`, `[...slug]`), `middleware.ts` matcher, `layout` va sahifadagi session/rol tekshiruvlari, API handler'lar (`route.ts`, `pages/api`) | test ichidagi namunalar |
| Laravel | `routes/web.php`, `routes/api.php` (`resource`, `apiResource`, guruhlar: `middleware`/`prefix`/`name`), `auth`, Spatie `role:`, admin middleware, controller'lar (`view()`, `abort_if`, `authorize`), migratsiyalar (jadval, `enum`, `foreignId`, rol ustuni), Blade (`@method`, `route()`, `__()`), `lang/*.json` | test ichidagi namunalar |
| Prisma, zod/yup | `schema.prisma` modellari va enum'lari (rollar, statuslar, egasi); zod/yup sxemalari va react-hook-form `register()` qoidalari formalarga | test ichidagi namunalar |
| Flask | `Flask()` va `Blueprint(url_prefix=)` zanjiri, `@bp.route`/`@bp.get`, Flask-Login, Flask-Security rollari, `before_request` tekshiruvlari, `abort(403)`, WTForms, Jinja shablonlari (`url_for`, `_()`), Flask-SQLAlchemy modellari, Flask-Babel `.po` | test ichidagi namunalar |
| Django (+ Django REST framework) | `urls.py` (`include`, `app_name`, `re_path`, DRF router), dekorator va mixin guard'lari, `user_passes_test`, guruhlar, `LoginRequiredMiddleware`, generic view'lar, `forms.py`/`ModelForm`, serializer'lar, modellar (`TextChoices`, egasi), shablonlar (`{% url %}`, `{% trans %}`, `{{ form }}`), `.po` tarjimalar | `fixtures/demo_django` |

`demo_django` ni sinash: `cd fixtures/demo_django`, keyin
`uv run --project ../.. python manage.py migrate`, `... manage.py seed`,
`... manage.py runserver 127.0.0.1:8810` (operator akkaunti: `operator` / `Operator-pass-1`).

## Server dastur

Onlayn server: foydalanuvchilar ro'yxatdan o'tadi, o'z domenlarini qo'shib tasdiqlaydi va ish
yaratadi. Yo'riqnomani Claude yozadi. Rejimlar:

| Rejim | Kirish | Nima bo'ladi |
|---|---|---|
| A | lokal dastur yaratgan `blueprint.json` + URL | server saytga o'zi kiradi, o'rganadi, yozadi |
| A' | lokal dastur yaratgan `bundle.zip` | sayt ichki tarmoqda: server faqat yozadi va tayyorlaydi |
| B | faqat URL | razvedka: sayt o'zi o'rganiladi (sahifalar, JS route'lar, formalar, kirish, Claude agenti) |
| A+B | `blueprint.json` + URL | blueprint asosiy, razvedka faqat yangi narsalarni qo'shadi |

```bash
cd server
uv sync
cp docker/.env.example docker/.env               # to'ldiring, chmod 600
cp docker/worker.env.example docker/worker.env   # faqat ANTHROPIC_API_KEY
docker compose -f docker/compose.yml up -d --build
```

- Sahifalar: `/accounts/register/`, `/domains/` (tasdiqlash: fayl, meta teg yoki DNS TXT),
  `/jobs/new/`, `/jobs/<id>/` (jonli jarayon). REST API: `/api/` (faqat sessiya bilan).
  Operatorlar: `/ops/`.
- Tasdiqlanmagan domenda faqat passiv rejim: ochiq sahifalar, ro'yxatdan o'tish va forma yo'q.
- Har bir foydalanuvchi uchun kunlik va oylik, butun server uchun oylik xarajat limiti bor.
- Claude API kaliti va boshqa sirlar faqat serverning o'zidagi env fayllarda turadi
  (`docker/.env`, `docker/worker.env`) va git'ga tushmaydi. Kalit faqat worker konteyneriga beriladi.
- O'rnatish, tarmoq cheklovlari, zaxira nusxa va kalitni almashtirish: [docs/DEPLOY.md](docs/DEPLOY.md).

Dasturchi uchun (Docker'siz): `uv run python manage.py migrate && uv run python manage.py runserver`
(dev sozlamalari, SQLite, fayllar `server/var/` da). Sekin testlar demo_shop'ni lokal dastur
muhitidan alohida jarayon sifatida ishga tushiradi: `uv run pytest -m slow`.

## Tuzilma

```
local/                    lokal dastur (alohida uv loyihasi)
  packages/schemas        blueprint, capture, manual sxemalari
  packages/scanner        kod tahlili (faqat lokalda)
  packages/core           saytni o'rganish, yozish, fayl tayyorlash, xavfsizlik
  yoriqnoma_local/        Django loyiha: sozlamalar, ishga tushirish, internet belgisi (net.py)
  projects/ runs/ settings_app/    Django ilovalar
  templates/ static/      HTMX sahifalar
  ubuntu/                 Ubuntu papkasi: yuklash.sh, start.sh, yig'uvchi skriptlar
  fixtures/               sinov saytlari: demo_shop, demo_django
  startup.bat             Windows'da ishga tushirish
server/                   server dastur (alohida uv loyihasi)
  packages/               schemas va core ning aynan nusxasi
  yoriqnoma_server/       Django loyiha: sozlamalar, celery
  accounts/ domains/ jobs/ scout/ security/ api/    Django ilovalar
  docker/                 Dockerfile'lar, compose.yml, Caddyfile, env shablonlari
Ubuntulinux/              Ubuntu serverga tashlanadigan papka (packets fayllari git'da yo'q)
packets/lokal/            Windows'ga internetsiz o'rnatish skriptlari (katta fayllar git'da yo'q)
docs/                     TZ, arxitektura, vazifalar, DEPLOY.md, sxemalar
```

`schemas` va `core` ikkala dasturda aynan bir xil turadi: birini o'zgartirsangiz, ikkinchisiga ham
ko'chiring. Buni `tests/test_shared_copies.py` tekshiradi.

## Tekshiruvlar

Har vazifa oxirida o'zgargan dastur papkasida (`local/` yoki `server/`) hammasi toza bo'lishi kerak:

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run pytest -m "not llm and not slow and not server"
uv run pytest -m llm                       # lokalda Ollama, serverda Claude kerak
```

Git hook'lari (ixtiyoriy): `uv run --directory local pre-commit install`.

## Uchinchi tomon fayllari

- `local/static/vendor/htmx.min.js` va `server/static/vendor/htmx.min.js` — [htmx](https://htmx.org)
  2.0.11, 0BSD litsenziyasi. CDN o'rniga shu nusxa ishlatiladi (lokal dastur internetsiz ishlaydi,
  server CSP tashqi skriptlarga ruxsat bermaydi).
