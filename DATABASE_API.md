# `database.py` — Ekip İçin Fonksiyon Rehberi

> **Kime:** Üye 2 (giriş, rezervasyon, dilekçe ekranları) ve Üye 3 (QR, Check-In/Out, testler)
> **Yazan:** Üye 1 (veritabanı) **Uyumlu olduğu şema:** `schema.sql` v2

`database.py`, uygulamanın veritabanına açılan **tek kapısıdır**. Arayüz (`ui_screens.py`) ve iş mantığı (`models_patterns.py`) SQL yazmaz; buradaki fonksiyonları çağırır. (Rapor Bölüm 5 — katmanlı mimari.)

---

## 1. Başlamadan önce

### Kurulum (herkes, bir kez)
```powershell
pip install psycopg2-binary
```

### Her terminal açılışında
```powershell
$env:DATABASE_URL="postgresql://KULLANICI:SIFRE@HOST:5432/VERITABANI?sslmode=require"
```
- Bağlantı adresini **koda yazmayın** ve **GitHub'a koymayın** (şifre içerir).
- Bulut (Neon / Supabase) adresini ekip içinde özel olarak paylaşın.

### Komut satırından
| Komut | Ne yapar |
|---|---|
| `py database.py` | Bağlantıyı test eder, varlık / şablon sayısını ve stok uyarılarını yazar |
| `py database.py --reset` | ⚠️ **Tüm tabloları silip** `schema.sql`'den yeniden kurar. Ortak bulut veritabanında **sadece Üye 1** çalıştırır |

### Kodda kullanım
```python
from database import get_db, DatabaseError

db = get_db()          # uygulama boyunca tek ortak bağlantı
```

---

## 2. Bilmeniz gereken 4 kural

1. **Her fonksiyon `dict` veya `list[dict]` döndürür.** Sütun adlarıyla erişin: `user["full_name"]`, `asset["current_stock"]`.
2. **Bulunamayan kayıt → `None`.** `get_...` ile tek kayıt isteyip bulamazsanız `None` gelir; kontrol edin.
3. **Kural ihlali → `DatabaseError`.** Saat çakışması, yetersiz stok, onaysız Check-In gibi durumları veritabanı reddeder. Mesaj Türkçe değil ama **kullanıcıya doğrudan gösterilebilecek kadar sade**:
   ```python
   try:
       db.create_reservation(...)
   except DatabaseError as e:
       messagebox.showerror("Rezervasyon yapılamadı", str(e))
   ```
4. **Ya hep ya hiç (transaction).** Birden fazla tabloya yazan fonksiyonlar (`create_reservation`, `finalize_checkout`, `report_fault_at_checkin` …) hata olursa **hiçbir şeyi kaydetmez**. Yarım kayıt oluşmaz.

### Veri tipleri
| Veritabanında | Python'da gelen | Not |
|---|---|---|
| `SERIAL`, `INTEGER` | `int` | |
| `NUMERIC` (stok, miktar) | `decimal.Decimal` | Hesap için `float(x)` yapın |
| `TIMESTAMPTZ` | `datetime` (saat dilimli) | Gönderirken de `datetime` verin |
| enum (`role`, `status` …) | `str` | ör. `"UNDERGRAD"`, `"APPROVED"` |
| `JSONB` | `list` / `dict` | |

### Sabit değerler (enum)
| Alan | Değerler |
|---|---|
| `role` | `UNDERGRAD`, `GRAD`, `INSTRUCTOR`, `LAB_ADMIN` |
| `semester` | `FALL`, `SPRING` |
| notification `type` | `REQUEST_RECEIVED`, `JOIN_REQUEST`, `REGISTRATION_CONFIRMED`, `REQUEST_REJECTED`, `SESSION_REMINDER` |
| asset event `event_type` | `USED`, `CONSUMED`, `BROKEN`, `FAULT_REPORTED`, `STATUS_CHANGED`, `RESTOCKED` |
| `category` | `DEVICE`, `GLASSWARE`, `CHEMICAL` |
| `unit` | `PIECE`, `ML` |
| asset `status` | `ACTIVE`, `MAINTENANCE`, `FAULTY` |
| `purpose` | `COURSE`, `RESEARCH`, `THESIS` |
| reservation `status` | `PENDING_APPROVAL` → `APPROVED` → `CHECKED_IN` → (`REPORTED`) → `COMPLETED`; ayrıca `REJECTED`, `CANCELLED` |
| feedback `type` | `FAULT_DAMAGE`, `MATERIAL_REQUEST`, `SUGGESTION_COMPLAINT`, `PETITION` |
| feedback `status` | `OPEN`, `IN_REVIEW`, `RESOLVED` |

---

## 3. Fonksiyonlar — kim, nerede kullanır?

| Bölüm | Fonksiyonlar | Asıl kullanan |
|---|---|---|
| 3.1 Giriş ve kullanıcılar | `authenticate`, `get_user`, `get_users`, `add_user`, `update_user`, `change_password`, `reset_password`, `hash_password` | Üye 2 (giriş), Üye 1 (Lab Admin) |
| 3.2 Envanter | `get_assets`, `get_asset`, `get_asset_by_serial`, `get_assets_by_ids`, `add_asset`, `update_asset`, `set_asset_status` | Üye 1, Üye 3 (QR) |
| 3.3 Şablon & müsaitlik | `get_templates`, `get_template_materials`, `get_available_qty`, `get_free_benches` | Üye 2 |
| 3.4 Rezervasyon & onay | `get_open_sessions`, `create_reservation`, `get_reservation`, `get_reservation_items`, `get_user_reservations`, `get_pending_approvals`, `get_session_members`, `approve_reservation`, `reject_reservation`, `cancel_reservation` | Üye 2 |
| 3.5 Check-In | `check_in`, `find_reservation_by_qr`, `check_in_by_qr`, `report_fault_at_checkin` | Üye 3 |
| 3.6 Check-Out | `report_consumption`, `get_session_reports`, `finalize_checkout` | Üye 3 |
| 3.7 Uyarılar | `get_stock_alerts` | Üye 1 (panel), Üye 3 (Observer) |
| 3.8 Dilekçe | `submit_feedback`, `get_feedback`, `update_feedback_status` | Üye 2 (form), Üye 1 (Lab Admin) |
| 3.9 Altyapı | `get_db`, `Database`, `transaction`, `init_schema`, `close`, `DatabaseError` | Herkes |
| 3.10 Haftalık lab kartları | `get_week_sessions`, `join_session` | Üye 2 |
| 3.11 Inbox (bildirimler) | `get_inbox`, `get_unread_count`, `mark_notification_read`, `mark_all_notifications_read` | Üye 2 (ana menü), Üye 1 |
| 3.12 Geçmiş kayıtları | `get_session_history`, `get_asset_history` | Üye 1 (Lab Admin), akademisyen ekranı |

---

### 3.1 Giriş ve kullanıcılar — FR-01

> **Şifreler:** Başlangıç verisindeki 7 kullanıcının şifresi **`1234`**. Tabloda görülen 64 karakterlik `password_hash`, bu şifrenin SHA-256 özetidir; şifrenin kendisi hiçbir yerde saklanmaz (NFR-01).

| Kullanıcı | Rol | Giriş bilgisi (kullanıcı adı) | Şifre |
|---|---|---|---|
| Ayşe Yılmaz | UNDERGRAD (3. sınıf, FALL) | `220101001` (okul no) | `1234` |
| Can Arslan | UNDERGRAD (3. sınıf, FALL) | `220101002` (okul no) | `1234` |
| Deniz Kara | UNDERGRAD (2. sınıf, FALL) | `230101007` (okul no) | `1234` |
| Zeynep Demir | GRAD | `GR2401005` (okul no) | `1234` |
| Prof. Dr. Elif Kaya | INSTRUCTOR | `elif.kaya@example.edu` (e-posta) | `1234` |
| Dr. Ali Şahin | INSTRUCTOR | `ali.sahin@example.edu` (e-posta) | `1234` |
| Mehmet Öztürk | LAB_ADMIN | `mehmet.ozturk@example.edu` (e-posta) | `1234` |

Öğrencilerin e-postaları da kayıtlı (`ayse.yilmaz@example.edu`, `can.arslan@example.edu`, `deniz.kara@example.edu`, `zeynep.demir@example.edu`): öğrenciler şifre değiştirirken okul numarasıyla birlikte e-postalarını da girer. Personel şifre değiştirirken yalnızca e-postasını girer.

#### `authenticate(login, password) -> dict | None`
**Rol bazlı giriş** (FR-01):

| Rol | Kullanıcı adı olarak ne girilir |
|---|---|
| `UNDERGRAD`, `GRAD` (öğrenciler) | **Okul numarası** |
| `INSTRUCTOR`, `LAB_ADMIN` (personel) | **E-posta adresi** (büyük/küçük harf ve boşluk önemsiz) |

- **Döner:** `{"user_id", "full_name", "school_no", "email", "role", "department"}` — şifre **dönmez**.
- Yanlış şifre, olmayan kullanıcı **veya yanlış türde giriş** (öğrencinin e-postayla, hocanın numarayla denemesi) → `None`. Hangisinin yanlış olduğu bilerek söylenmez; ekranda tek bir genel mesaj gösterin.
```python
user = db.authenticate(login_entry.get(), password_entry.get())
if user is None:
    show_error("Giriş bilgileri hatalı.\nÖğrenciler: okul numarası · Akademisyen / Lab Sorumlusu: e-posta")
elif user["role"] == "INSTRUCTOR":
    open_instructor_menu(user)
```

#### `get_user(user_id) -> dict | None`
ID'si bilinen kullanıcının bilgileri (şifre hariç).

#### `get_users(role=None) -> list[dict]`  *(Lab Admin)*
Kullanıcı listesi; `role` verilirse filtreler (`"UNDERGRAD"` …).

Kullanıcı bilgilerinde (dönen dict'lerde) ayrıca şu alanlar var: `phone` (isteğe bağlı), `class_year` (1–4) ve `semester` (**`FALL`** = güz dönemi, **`SPRING`** = bahar dönemi). Son ikisi **yalnızca lisans öğrencilerinde** dolu; diğer rollerde `None`. Örnek: 3. sınıf + `FALL` = 5. yarıyıl. Fonksiyonlar `"fall"`, `"Güz"`, `"bahar"` gibi yazımları da kabul edip `FALL` / `SPRING`'e çevirir; eski usul sayı verilirse tek sayı → `FALL`, çift sayı → `SPRING` olur.

#### `add_user(full_name, school_no, email, role, password, department="Chemistry", phone=None, class_year=None, semester=None) -> dict`  *(Lab Admin)*
Yeni kullanıcı ekler; şifre yalnızca özet olarak kaydedilir.
```python
db.add_user("Ece Ak", "240101009", "ece.ak@example.edu", "UNDERGRAD", "gecici123",
            class_year=1, semester="FALL", phone="0555 111 2233")
```
- `FALL` / `SPRING` dışında bir dönem (ör. `"summer"`) → `DatabaseError("Semester must be FALL or SPRING.")`
- Personele sınıf / yarıyıl → `DatabaseError("Class year / semester can only be set for undergraduate students.")`
- Aynı `school_no` veya e-posta (büyük/küçük harf fark etmez) → `DatabaseError("This record already exists …")`
- Geçersiz e-posta → `DatabaseError("E-mail address is not valid.")`
- 4 karakterden kısa şifre → `DatabaseError("Password must be at least 4 characters.")`

#### `update_user(user_id, **fields) -> dict`  *(Lab Admin)*
`full_name`, `school_no`, `email`, `role`, `department`, `phone`, `class_year`, `semester` alanlarını günceller. **Şifre bununla değişmez.**
```python
db.update_user(1, email="ayse.y@example.edu")
db.update_user(1, semester="SPRING")                # bahar dönemine geçiş
db.update_user(1, class_year=4, semester="FALL")   # yeni yıl: 4. sınıf güz
```

#### `set_user_email(user_id, email) -> dict`
Yalnızca e-postayı değiştirmek için kısayol (`update_user(user_id, email=...)` ile aynı).

#### `change_password(email, old_password, new_password, school_no=None) -> None`
Kullanıcının kendi şifresini değiştirmesi. **E-posta herkes için zorunlu**, okul numarası yalnızca öğrenciler için:

| Rol | Girilecek bilgiler |
|---|---|
| Öğrenci (`UNDERGRAD`, `GRAD`) | **Okul no + e-posta** + mevcut şifre + yeni şifre |
| Personel (`INSTRUCTOR`, `LAB_ADMIN`) | **E-posta** + mevcut şifre + yeni şifre |

- Bilgiler aynı kullanıcıya ait değilse veya mevcut şifre yanlışsa → `DatabaseError` (tek genel mesaj).
- Yeni şifre eskisiyle aynıysa veya 4 karakterden kısaysa → `DatabaseError`.
- Şifresini **unutan** kullanıcı bunu kullanamaz → Lab Admin `reset_password` ile yeni şifre verir.
```python
# "Şifremi değiştir" penceresi (Üye 2) — giriş yapan kullanıcının rolüne göre alanlar
is_student = user["role"] in ("UNDERGRAD", "GRAD")
# öğrenci: okul no + e-posta + mevcut + yeni + yeni(tekrar)   |   personel: e-posta + mevcut + yeni + yeni(tekrar)
if new_pw != new_pw_again:
    show_error("Yeni şifreler aynı değil")
else:
    try:
        db.change_password(email_entry.get(), old_pw, new_pw,
                           school_no=no_entry.get() if is_student else None)
        show_info("Şifreniz değiştirildi")
    except DatabaseError as e:
        show_error(str(e))
```

#### `reset_password(user_id, new_password) -> None`  *(Lab Admin)*
Eski şifreyi bilmeden yeni şifre atar (şifresini unutan kullanıcı için).

#### `hash_password(password) -> str`  *(modül fonksiyonu)*
Şifrenin SHA-256 özetini üretir. Normalde yukarıdaki fonksiyonlar bunu kendisi kullanır.

---

### 3.2 Envanter — FR-02, Lab Admin

#### `get_assets(category=None) -> list[dict]`
Envanter kartları için tüm varlıklar. `category` verilirse filtreler (`"DEVICE"`, `"GLASSWARE"`, `"CHEMICAL"`).
Her satırda tablodaki sütunlara ek olarak:
- `is_low_stock` → `True` ise karta kırmızı "Kritik stok" rozeti
- `fragility_index` → `breakage_count / breakage_threshold` (1.0 = sınıra ulaştı)
```python
for a in db.get_assets("CHEMICAL"):
    card(a["name"], a["brand"], a["photo_url"], f'{a["current_stock"]} {a["unit"]}', a["status"])
```

#### `get_asset(asset_id) -> dict | None`
Tek bir varlığın kart bilgisi.

#### `get_asset_by_serial(serial_no) -> dict | None`
Seri numarasıyla (QR kodun içeriği) varlık bulur. QR doğrulama ve QR görseli üretirken kullanılır.

#### `get_assets_by_ids(asset_ids) -> list[dict]`
Birden fazla varlığı tek sorguda getirir (ör. Check-Out sonrası güncellenen varlıklar).

#### `add_asset(**fields) -> dict`  *(Lab Admin)*
Yeni varlık ekler, eklenen satırı döndürür. Geçerli alanlar: `name, brand, serial_no, category, unit, current_stock, critical_threshold, breakage_count, breakage_threshold, photo_url, status`.
```python
db.add_asset(name="Pipette 10 ml", serial_no="GLS-PIP-10", category="GLASSWARE",
             unit="PIECE", current_stock=30, critical_threshold=5)
```
- Aynı `serial_no` → `DatabaseError` ("This record already exists …")
- Kimyasala `PIECE` birimi → `DatabaseError` (BR-04)

#### `update_asset(asset_id, **fields) -> dict`  *(Lab Admin)*
Sadece verilen alanları günceller. Listede olmayan alan adı → `DatabaseError`.
```python
db.update_asset(14, current_stock=30, photo_url="https://…/beaker.jpg")
```

#### `set_asset_status(asset_id, status) -> dict`  *(Lab Admin)*
`ACTIVE` / `MAINTENANCE` / `FAULTY` yapar. `MAINTENANCE` veya `FAULTY` olan varlık artık rezerve edilemez.

---

### 3.3 Şablon ve müsaitlik — FR-03, FR-04, FR-11, BR-03

#### `get_templates() -> list[dict]`
Rezervasyon formundaki deney açılır listesi için: `{"template_id", "name", "category"}`.
Başlangıç verisinde **18 şablon** var (Analytical, Organic, Physical, Inorganic) — Master Plan'daki 15–20 deney türü şartı.

#### `get_template_materials(template_id) -> list[dict]`
Seçilen şablonun malzemelerini **forma otomatik doldurmak** için (FR-03). JSONB listesini varlık bilgileriyle birleştirir.
- **Döner:** `asset_id, name, serial_no, category, unit, current_stock, status, qty` (`qty` = şablondaki varsayılan miktar)
```python
for m in db.get_template_materials(1):      # Acid–Base Titration
    form.add_row(m["name"], m["qty"], m["unit"])   # Burette 50 ml | 1 | PIECE ...
```

#### `get_available_qty(asset_id, start, end, reservation_id=None, session_id=None) -> float`
Bir varlığın verilen saat aralığında **gerçekten kullanılabilir** miktarı (BR-03):
`mevcut stok − çakışan APPROVED / CHECKED_IN / REPORTED rezervasyonlarda ayrılmış miktar`.
- Formda "En fazla 270 ml seçebilirsiniz" gibi bilgi göstermek için.
- `session_id`: öğrenci bir oturuma katılıyorsa verin; oturumun kendi ayırdığı şeyler "dolu" sayılmaz.
- Asıl kontrol zaten `create_reservation` içinde veritabanında yapılır; bu fonksiyon kullanıcıyı önceden uyarmak içindir.

#### `get_free_benches(start, end, session_id=None) -> list[dict]`
Saat aralığında boş olan lab masaları (`asset_id, name, serial_no`) — masa seçim kutusu için (FR-11).
- Oturum içinde `session_id` verin: oturumun masaları seçilebilir görünür, **başka öğrencinin aldığı masa görünmez**.

---

### 3.4 Rezervasyon ve onay — FR-05, FR-06, BR-01, BR-06

#### `get_open_sessions(from_time=None) -> list[dict]`
Lisans öğrencisinin katılabileceği lab oturumları (APPROVED / CHECKED_IN, henüz bitmemiş).
- **Döner:** `session_id, start_time, end_time, status, template_id, template, instructor_id, instructor`

#### `create_reservation(user_id, template_id, purpose, start, end, items, session_id=None, room=None, target_group=None, target_class_year=None) -> dict`
Rezervasyonu ve kalemlerini **tek seferde** kaydeder.
- **Lab oturumu açan akademisyen** için üç ek bilgi (hepsi isteğe bağlı): `room` (ör. `"Chemistry Lab A (Z-12)"`), `target_group` (ör. `"Chemistry 2nd year, Fall"`), `target_class_year` (ör. `2` → yalnızca 2. sınıf öğrencileri görebilir ve katılabilir).
- `items`: `[(asset_id, miktar), ...]` — **seçilen lab masasını da ekleyin**.
- `purpose`: `"COURSE"`, `"RESEARCH"` veya `"THESIS"`.
- **Döner:** `{"reservation_id", "status"}`. Başlangıç durumunu veritabanı belirler:

| Kim | Ne oluşturur | Durum |
|---|---|---|
| INSTRUCTOR | Lab oturumu (`purpose="COURSE"`, `session_id` yok) veya araştırma | `APPROVED` |
| GRAD | `RESEARCH` / `THESIS` | `APPROVED` |
| UNDERGRAD | Sadece bir oturuma katılım (`session_id` **zorunlu**) | `PENDING_APPROVAL` |

```python
# Ayşe, Prof. Kaya'nın oturumuna (#1) Lab Bench 2 ile katılıyor
mats  = db.get_template_materials(session["template_id"])
items = [(2, 1)] + [(m["asset_id"], m["qty"]) for m in mats]
res = db.create_reservation(user["user_id"], session["template_id"], "COURSE",
                            session["start_time"], session["end_time"], items,
                            session_id=session["session_id"])
# res -> {"reservation_id": 7, "status": "PENDING_APPROVAL"}
```
**Veritabanının reddettiği durumlar (`DatabaseError`):**
- Aynı cihaz / masa çakışan saatte dolu (BR-01) → `Time conflict: "UV-Vis Spectrophotometer" is already reserved …`
- Yetersiz stok (BR-03) → `Insufficient stock for "Hydrochloric Acid 0.1 M": requested 300, available 270 ML`
- Varlık bakımda / arızalı → `Asset "Rotary Evaporator" cannot be reserved (status MAINTENANCE)`
- Lisans öğrencisi oturumsuz → `Undergraduates can only reserve inside an instructor-led lab session`
- Akademisyen olmayan `COURSE` oturumu açmaya çalışırsa → `Only instructors can create lab sessions (COURSE)`
- Oturum saatlerinin dışına taşan talep, adet birimli varlığa küsuratlı miktar (2.5 adet)

> Not: Çakışma kuralı yarı açık aralıktır `[başlangıç, bitiş)`: 14:00–16:00 ile 16:00–17:00 **çakışmaz**.

#### `get_reservation(reservation_id) -> dict | None`
Rezervasyonun tüm sütunları + `owner` (adı), `owner_role`, `template` (şablon adı).

#### `get_reservation_items(reservation_id) -> list[dict]`
Rezervasyonun kalemleri + varlık bilgisi (`name, serial_no, category, unit, current_stock`, `requested_qty, used_qty, damaged_qty`). Check-In ekranı ve Check-Out formu için.

#### `get_user_reservations(user_id) -> list[dict]`
"Rezervasyonlarım" ekranı: kullanıcının tüm rezervasyonları, en yenisi üstte.

#### `get_pending_approvals(instructor_id) -> list[dict]`
Akademisyenin onay paneli (FR-06): kendi oturumlarına gelen bekleyen katılım istekleri.
- **Döner:** `reservation_id, instructor_id, session_id, student, school_no, template, start_time, end_time, bench_devices`

#### `get_session_members(session_id) -> list[dict]`
Oturumdaki öğrencilerin listesi ve durumları (`reservation_id, status, user_id, full_name, school_no, email`). Yoklama için `user_id` kullanılır.

#### `approve_reservation(reservation_id, instructor_id) -> dict`
#### `reject_reservation(reservation_id, instructor_id) -> dict`
Bekleyen isteği onaylar / reddeder. Döner: `{"reservation_id", "status"}`.
- Sadece **o oturumun akademisyeni** yapabilir; başkası → `DatabaseError`.
- Onay anında çakışma ve stok kontrolü **tekrar çalışır** (BR-06): arada masa başkasına gittiyse onay reddedilir.

#### `cancel_reservation(reservation_id) -> dict`
Rezervasyonu `CANCELLED` yapar (Check-In'e kadar veya Check-In sırasında).

---

### 3.5 Check-In — FR-07, BR-02

#### `check_in(reservation_id, serial_no=None) -> dict`
`APPROVED` → `CHECKED_IN`.
- `serial_no` verilirse (elle yazılan seri no veya "QR okut" simülasyonu) bu numara **rezervasyondaki bir varlığa ait olmalı**, yoksa `DatabaseError("Serial number / QR code does not match this reservation.")`.
- Lab oturumu için sıra: **önce akademisyen** oturumu açar (`check_in(session_id)`), **sonra** öğrenciler tek tek check-in yapar. Sıra bozulursa → `The instructor has not opened (checked in) the session yet`.
- Onaylanmamış (`PENDING_APPROVAL`) rezervasyon check-in yapamaz.
```python
db.check_in(1)                     # Prof. Kaya oturumu açar
db.check_in(2, serial_no="BNC-02") # Ayşe masasının QR'ını okutur
```

#### `find_reservation_by_qr(user_id, serial_no) -> dict | None`
Rezervasyon numarasını bilmeden QR okutma için. Kullanıcının, okutulan varlığı içeren **APPROVED** rezervasyonunu bulur (birden fazlaysa şu ana en yakın olanı).
- **Döner:** `reservation_id, session_id, purpose, status, start_time, end_time, template, asset_id, asset_name, serial_no` — bulunamazsa `None`.
- Öğrenci masasının / cihazın QR'ını okutunca kendi rezervasyonu; akademisyen kendi oturumundaki bir masanın QR'ını okutunca **oturumun kendisi** bulunur.
- Check-In penceresinde "Bu rezervasyon için giriş yapılsın mı?" onayını göstermek için kullanışlı.

#### `check_in_by_qr(user_id, serial_no) -> dict`
**Tek tık QR Check-In** (FR-07): `find_reservation_by_qr` + `check_in` bir arada.
- **Döner:** `{"reservation_id", "status": "CHECKED_IN"}`
- Uygun rezervasyon yoksa (başkasının masası, onay bekleyen istek, zaten giriş yapılmış) → `DatabaseError("No approved reservation of yours contains this QR code / serial number.")`
- Oturum kuralları aynen geçerli: akademisyen oturumu açmadan öğrenci okutursa → `The instructor has not opened (checked in) the session yet`.
```python
# QR simülasyon penceresi (Üye 3)
try:
    res = db.check_in_by_qr(user["user_id"], scanned_serial)   # ör. "BNC-02"
    show_info(f"Giriş yapıldı (rezervasyon #{res['reservation_id']})")
except DatabaseError as e:
    show_error(str(e))
```

#### `report_fault_at_checkin(reservation_id, user_id, asset_id, description) -> dict`
Rapor 4.6 istisna akışı: teslim alınan cihaz arızalıysa **tek işlemde** üç şey olur:
1. `FAULT_DAMAGE` dilekçesi açılır, 2. varlık `FAULTY` olur, 3. rezervasyon `CANCELLED` olur.
Döner: `{"report_id"}`.

---

### 3.6 Check-Out — FR-08, BR-05, BR-07

Stoktan **ne kadar düşüleceğini bu dosya hesaplamaz.** Bunu Üye 3'ün **Strategy** sınıfları yapar (`DeviceStrategy`, `GlasswareStrategy`, `ChemicalStrategy`); `database.py` sonucu güvenle kaydeder.

İki akış var:

| Akış | Adımlar |
|---|---|
| **Oturumlu** (lisans) | Her öğrenci `report_consumption` → `REPORTED` · Akademisyen `get_session_reports` ile hepsini görür · `finalize_checkout([session, *öğrenciler], ...)` → hepsi `COMPLETED` |
| **Oturumsuz** (YL / akademisyen araştırması) | Kullanıcı formu doldurur → doğrudan `finalize_checkout([res_id], ..., item_reports=...)` → `COMPLETED` |

#### `report_consumption(reservation_id, reports) -> dict`
Öğrencinin kendi kullanımını bildirmesi: `CHECKED_IN` → `REPORTED`. **Stok değişmez.**
`REPORTED` durumundayken tekrar çağrılabilir (düzeltme).
```python
db.report_consumption(2, [
    {"asset_id": 17, "used_qty": 50},                    # 50 ml HCl
    {"asset_id": 13, "used_qty": 3, "damaged_qty": 1},   # 3 erlen, 1'i kırıldı
])
```

> v2.3: `report_consumption` / `finalize_checkout` her kalemin bildirim zamanını (`reported_at`) kaydeder ve `finalize_checkout` her kalem için **malzeme geçmişine** (`asset_events`) `USED` / `CONSUMED` / `BROKEN` satırı yazar. Ekstra bir şey yapmanız gerekmez (bkz. 3.12).

#### `get_session_reports(session_id) -> list[dict]`
Akademisyenin **birleşik Check-Out formu** için: oturumdaki tüm öğrencilerin tüm kalemleri.
Döner: `reservation_id, status, full_name, asset_id, name, category, unit, requested_qty, used_qty, damaged_qty`.

#### `finalize_checkout(reservation_ids, stock_changes, item_reports=None) -> list[dict]`
Onaylanan Check-Out'u **tek işlemde** uygular: stok + kırılma sayacı + durumlar.
- `reservation_ids`: `COMPLETED` yapılacak rezervasyonlar (oturumlu: `[session_id, *öğrenci_idleri]`, oturumsuz: `[res_id]`)
- `stock_changes`: Strategy'nin ürettiği liste — `[{"asset_id", "stock_delta", "breakage_delta"}]` (stoktan düşüş **negatif** sayı)
- `item_reports`: sadece oturumsuz akışta — `{res_id: [{"asset_id", "used_qty", "damaged_qty"}]}`
- **Döner:** güncellenen varlıkların güncel kart bilgisi (`is_low_stock` dahil) → **Observer'a verilir**.
- Bir varlığın stoku 0'ın altına inecekse **hiçbir şey kaydedilmez** → `Stock cannot go below 0 …` (BR-03, NFR-04).

```python
# models_patterns.py — CheckOutService (Üye 3)
changes = []
for row in db.get_session_reports(session_id):
    strategy = STRATEGIES[row["category"]]          # Strategy pattern
    changes.append(strategy.calculate(row))         # {"asset_id", "stock_delta", "breakage_delta"}

member_ids = [m["reservation_id"] for m in db.get_session_members(session_id)
              if m["status"] == "REPORTED"]
updated = db.finalize_checkout([session_id, *member_ids], changes)

for asset in updated:                               # Observer pattern
    stock_subject.check_and_notify(asset)
```
> Aynı varlık birden fazla öğrencide geçiyorsa `changes` listesinde birden fazla satır olabilir; sorun değil, hepsi toplanır.

---

### 3.7 Uyarılar — FR-09, BR-05

#### `get_stock_alerts() -> list[dict]`
Lab Admin uyarı panelinin verisi. Döner: `asset_id, name, category, alert_type, message`.

| `alert_type` | Ne zaman |
|---|---|
| `LOW_STOCK` | Cam malzeme / kimyasal: `current_stock <= critical_threshold` |
| `BREAKAGE` | Cam malzeme: `breakage_count >= breakage_threshold` |
| `OUT_OF_SERVICE` | Varlık `MAINTENANCE` veya `FAULTY` |

- Panel ilk açıldığında listeyi bununla doldurun; Check-Out sonrası anlık uyarıyı **Observer** verir.

---

### 3.8 Dilekçe / şikâyet / arıza — FR-10

#### `submit_feedback(user_id, type_, title, description, asset_id=None) -> dict`
Yeni kayıt açar (durum `OPEN`). `type_` sonunda alt çizgi var (Python'daki `type` ile karışmasın).
- `FAULT_DAMAGE` türünde `asset_id` **zorunlu**.
```python
db.submit_feedback(user["user_id"], "MATERIAL_REQUEST", "KMnO4 talebi", "500 g gerekiyor")
```

#### `get_feedback(status=None, user_id=None) -> list[dict]`
Liste, en yenisi üstte. Filtreler isteğe bağlı:
- Lab Admin: `get_feedback(status="OPEN")`
- Öğrencinin kendi kayıtları: `get_feedback(user_id=5)`
Ek alanlar: `full_name` (gönderen), `asset_name`.

#### `update_feedback_status(report_id, status) -> dict`  *(Lab Admin)*
`OPEN` → `IN_REVIEW` → `RESOLVED`.

---

### 3.9 Altyapı

| Ad | Ne işe yarar |
|---|---|
| `get_db()` | Uygulamanın tek ortak `Database` nesnesini verir. **Her yerde bunu kullanın**, kendiniz `Database()` oluşturmayın. |
| `Database(dsn=None)` | Bağlantı nesnesi. `dsn` verilmezse `DATABASE_URL`'den okur; o da yoksa `DatabaseError`. Testlerde farklı veritabanı için `Database("postgresql://…test")` kullanılabilir. |
| `DatabaseError` | Tüm veritabanı / iş kuralı hatalarının tipi. `str(e)` kullanıcıya gösterilebilir. |
| `db.transaction()` | Birden fazla işlemi tek pakette yapmak için `with` bloğu. Normalde gerekmez; yeni bir fonksiyon yazılırken kullanılır. |
| `db.init_schema()` | `schema.sql`'i çalıştırır (`--reset` bunu kullanır). ⚠️ Her şeyi siler. |
| `db.close()` | Bağlantıyı kapatır — uygulama kapanırken çağırın. |
| `_connection`, `_all`, `_one`, `_set_status`, `_save_item_reports`, `_clean_message` | Alt çizgiyle başlayanlar **iç yardımcılardır**; dışarıdan çağırmayın. |

---

### 3.10 Haftalık lab kartları ve katılım — FR-06 (v2.3)

#### `get_week_sessions(user_id, week_start=None) -> list[dict]`
Öğrencinin ana menüsündeki **"Bu haftanın lab oturumları"** kartları. Pazartesi–Pazar (İstanbul saati).
- `week_start`: istenen haftanın herhangi bir günü (`date`); verilmezse **bu hafta**.
- Lisans öğrencisi yalnızca **kendi sınıfına** açılan (veya sınıf sınırı olmayan) oturumları görür. Akademisyen / admin hepsini görür.
- Her kart: `session_id, template_id, experiment, instructor, start_time, end_time, status, room, target_group, target_class_year, total_benches, free_benches, my_reservation_id, my_status, can_join`
  - `my_status`: `None` (katılmadı), `PENDING_APPROVAL`, `APPROVED`, `CHECKED_IN`, `REPORTED`, `COMPLETED`
  - `can_join`: kartta **"Katıl"** düğmesi aktif mi (oturum bitmemiş, boş masa var, öğrenci henüz katılmamış)
```python
for c in db.get_week_sessions(user["user_id"]):
    card(c["experiment"], c["instructor"], c["start_time"], c["room"], c["target_group"],
         f'{c["free_benches"]}/{c["total_benches"]} boş masa',
         badge=c["my_status"], join_enabled=c["can_join"])
```

#### `join_session(user_id, session_id, full_name, email, bench_id=None) -> dict`
Karta tıklandıktan sonraki **bilgi doğrulama** penceresi (ad soyad + e-posta) ve katılım.
1. Ad soyad ve e-posta, giriş yapan öğrenciyle eşleşmeli. Büyük/küçük harf, fazla boşluk ve Türkçe harf farkı önemsiz (`"DENİZ  KARA"` = `"Deniz Kara"`). Eşleşmezse → `DatabaseError("Name or e-mail does not match your account.")`
2. `bench_id` verilmezse oturumun **ilk boş masası** atanır.
3. Şablondaki cam malzeme ve kimyasallar otomatik eklenir (cihazlar oturuma aittir).
4. İstek `PENDING_APPROVAL` olarak kaydedilir; öğrencinin Inbox'ına **"isteğiniz alındı"**, akademisyenin Inbox'ına **"yeni katılım isteği"** düşer.
- **Döner:** `{"reservation_id", "status", "bench_id", "bench"}`
- Diğer hatalar: başka sınıfın oturumu (`This lab session is for class year 3 students …`), dolu oturum (`This lab session is full …`), öğrenci olmayan kullanıcı.
```python
try:
    r = db.join_session(user["user_id"], card["session_id"], name_entry.get(), email_entry.get())
    show_info(f"İsteğiniz alındı — masanız: {r['bench']}. Onay e-postası Inbox'ınıza gelecek.")
except DatabaseError as e:
    show_error(str(e))
```

---

### 3.11 Inbox — uygulama içi "e-posta" bildirimleri (v2.3)

Gerçek e-posta gönderilmez (UML Guide: harici SMTP kapsam dışı). Bildirimler `notifications` tablosuna yazılır ve ana menünün sol altındaki **Inbox**'ta e-posta gibi gösterilir. **Bildirimleri veritabanı kendisi oluşturur**; ekranların bir şey yapması gerekmez:

| Olay | Kime | `type` | Ne zaman görünür |
|---|---|---|---|
| Öğrenci oturuma katılım isteği gönderir | Öğrenci | `REQUEST_RECEIVED` | Hemen |
| 〃 | Oturumun akademisyeni | `JOIN_REQUEST` | Hemen |
| Akademisyen onaylar | Öğrenci | `REGISTRATION_CONFIRMED` ("kaydınız başarıyla gerçekleşti") | Hemen |
| 〃 | Öğrenci | `SESSION_REMINDER` | **Oturumdan 1 saat önce** |
| Akademisyen reddeder | Öğrenci | `REQUEST_REJECTED` | Hemen |
| YL öğrencisi / akademisyen araştırma veya tez rezervasyonu yapar (v2.5, oturumsuz) | Rezervasyon sahibi | `REGISTRATION_CONFIRMED` ("Your booking is confirmed") | Hemen |
| 〃 | Rezervasyon sahibi | `SESSION_REMINDER` ("Your booking starts in 1 hour") | **Başlamadan 1 saat önce** |
| Rezervasyon iptal edilir | — | Henüz görünmemiş hatırlatma silinir | — |

> v2.5: Oturumsuz rezervasyonlar (`RESEARCH` / `THESIS`) da mesaj alır; yeni tür eklenmedi, mevcut `REGISTRATION_CONFIRMED` ve `SESSION_REMINDER` kullanılır. Mevcut veritabanına `migration_v2_5_booking_notifications.sql` bir kez çalıştırılarak eklenir.

Hatırlatma için zamanlayıcı gerekmez: onay anında `deliver_at = başlangıç − 1 saat` ile kaydedilir; Inbox yalnızca zamanı gelmiş (`deliver_at <= şimdi`) mesajları gösterir.

#### `get_inbox(user_id, unread_only=False, limit=50) -> list[dict]`
Zamanı gelmiş mesajlar, en yenisi üstte: `notification_id, reservation_id, type, recipient_email, title, body, deliver_at, read_at, is_read`. `recipient_email` "Kime:" satırında, `body` çok satırlı mesaj metni.

#### `get_unread_count(user_id) -> int`
Inbox düğmesindeki kırmızı sayı rozeti. Ana menü birkaç saniyede bir (ör. `after(30000, ...)`) çağırıp yenileyebilir.

#### `mark_notification_read(notification_id, user_id) -> None` · `mark_all_notifications_read(user_id) -> None`
Mesaj açılınca okundu işaretlenir. `user_id` verilir ki kimse başkasının mesajını değiştiremesin.
```python
inbox_button.configure(text=f"Inbox ({db.get_unread_count(user['user_id'])})")
for m in db.get_inbox(user["user_id"]):
    row(m["title"], m["deliver_at"], bold=not m["is_read"])          # tıklanınca:
    # show_mail(f"Kime: {m['recipient_email']}", m["title"], m["body"]); db.mark_notification_read(m["notification_id"], user["user_id"])
```

---

### 3.12 Geçmiş kayıtları (v2.3)

#### `get_session_history(from_date=None, to_date=None, instructor_id=None) -> list[dict]`
**Lab oturumu kayıtları:** hangi tarihte, hangi saatte, hangi laboratuvarda, hangi akademisyen, hangi deney, hangi sınıf için. En yenisi üstte; filtrelerin hepsi isteğe bağlı.
- Alanlar: `session_id, session_date, start_hhmm, end_hhmm, start_time, end_time, status, room, target_group, target_class_year, instructor_id, instructor, template_id, experiment, experiment_category, registered_students, completed_students`
```python
for h in db.get_session_history(from_date=date(2026, 9, 1), instructor_id=4):
    print(h["session_date"], h["start_hhmm"], h["room"], h["experiment"], h["target_group"], h["registered_students"])
# 2026-11-26 14:00 Chemistry Lab A (Z-12) Acid–Base Titration Chemical Engineering 3rd year, Fall 2
```

#### `get_asset_history(asset_id, limit=100) -> list[dict]`
**Malzeme geçmişi:** hangi malzeme, ne zaman, hangi deneyde, kim tarafından kullanıldı / tüketildi / kırıldı; ne zaman arızalandı, bakıma alındı veya stok eklendi. Kayıtlar otomatik oluşur:

| `event_type` | Ne zaman yazılır |
|---|---|
| `USED` | Check-Out onayında, cihaz / cam malzeme kullanıldıysa (`finalize_checkout`) |
| `CONSUMED` | Check-Out onayında, kimyasal kullanıldıysa (miktar ml) |
| `BROKEN` | Check-Out onayında, kırık / hasarlı adet varsa |
| `FAULT_REPORTED` | Check-In'de arıza bildirildiğinde (`report_fault_at_checkin`) |
| `STATUS_CHANGED` | Durum değişince (ör. `ACTIVE -> MAINTENANCE`), kim yaparsa yapsın |
| `RESTOCKED` | Stok arttırılınca (`update_asset(..., current_stock=...)`) |

- Alanlar: `event_id, event_type, quantity, unit, created_at, experiment, user_name, reservation_id, note`
```python
for e in db.get_asset_history(16):      # Reflux Condenser
    print(e["created_at"], e["event_type"], e["quantity"], e["experiment"], e["user_name"])
# 2026-11-20 15:00 BROKEN 1 Organic Synthesis (Aspirin) Zeynep Demir
# 2026-11-20 15:00 USED   1 Organic Synthesis (Aspirin) Zeynep Demir
```

---

## 4. Uçtan uca örnek (Rapor 4.5 senaryosu)

```python
from database import get_db, DatabaseError
db = get_db()

kaya = db.authenticate("elif.kaya@example.edu", "1234")   # Prof. Kaya (e-posta ile)
ayse = db.authenticate("220101001", "1234")               # Ayşe (okul no ile)

session = db.get_open_sessions()[0]             # Perşembe 14:00–16:00 titrasyon oturumu
bench   = db.get_free_benches(session["start_time"], session["end_time"],
                              session_id=session["session_id"])[0]
mats    = db.get_template_materials(session["template_id"])

res = db.create_reservation(ayse["user_id"], session["template_id"], "COURSE",
                            session["start_time"], session["end_time"],
                            [(bench["asset_id"], 1)] + [(m["asset_id"], m["qty"]) for m in mats],
                            session_id=session["session_id"])        # PENDING_APPROVAL

db.approve_reservation(res["reservation_id"], kaya["user_id"])       # APPROVED
db.check_in(session["session_id"])                                   # oturum açıldı
db.check_in(res["reservation_id"], serial_no=bench["serial_no"])     # Ayşe QR
db.report_consumption(res["reservation_id"], [{"asset_id": 18, "used_qty": 50}])   # REPORTED
# ... Strategy hesaplar, akademisyen onaylar:
updated = db.finalize_checkout([session["session_id"], res["reservation_id"]],
                               [{"asset_id": 18, "stock_delta": -50, "breakage_delta": 0}])
print(db.get_stock_alerts())
```

---

## 5. Ekip kuralları

- **SQL sadece `database.py`'de.** Başka dosyada `cursor.execute(...)` yazmayın. Yeni bir sorgu lazımsa Üye 1'e iletin veya PR ile `database.py`'ye fonksiyon ekleyin.
- **`schema.sql` değişirse `database.py` de güncellenmeli.** Tablo / sütun adı değişikliği sorguları bozar.
- **Ortak bulut veritabanında `--reset` sadece Üye 1.** Diğerleri için tehlikeli: herkesin verisini siler.
- **Şifre / `DATABASE_URL` asla GitHub'a gitmez.** `.env` kullanırsanız `.gitignore`'a ekleyin.
- **Testler (Üye 3):** Fonksiyonlar doğrudan `pytest` ile test edilebilir; GUI açmaya gerek yok. Tetikleyici hata mesajları "Negatif / Sınır durum" test senaryoları için hazır.
