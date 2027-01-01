# Arayüz işlev envanteri

> **Amaç:** arayüz sıfırdan yazılırken hiçbir işlev kaybolmasın. Burada renk, düzen ya da yazı tipi yok; yalnız ne
> yapıldığı, hangi durumda ne göründüğü ve nereden beslendiği var. Yeni arayüz her satırı karşılamalı ya da taşındığı
> yeri "eski işlev → yeni yeri" tablosunda göstermeli.
> **Ölçüldüğü yer:** `ui/src`, 2027-01-01. Arayüz dili İngilizce; tırnak içindeki metinler bugünkü metinlerdir.
> Uçların tipleri `ui/src/api.ts`, sunucu karşılıkları `src/citefield/api.py` içindedir.

## 1. Değişmemesi gereken sözler

1. Otomatik onaylanan değer ile insanın onayladığı değer **ayrı** görünür (`auto` / `approved` / `corrected` / `review`).
2. İncelemedeki her değer, neden orada olduğunu (`reasons`) kendi satırında söyler.
3. Değerin kutusu modelin çizdiği değil, belgedeki kelimelerin yeridir; kutusu olmayan değer bunu açıkça söyler.
4. Düzeltilen değerin yanında okunan ilk değer (`extracted_value`) durur.
5. Her karar alanın `version` değeriyle gönderilir. Sunucu 409 dönerse hiçbir şey onaylanmış sayılmaz, belge yenilenir.
6. Basılı tutulan `a` / `Enter` kuyruğu kendi kendine onaylamaz; bir kayıt sürerken ikinci onay gitmez.
7. Kullanıcı verisi yenileme hatasında ekrandan silinmez; "eski olabilir" notu eklenir.

## 2. Rotalar ve URL parametreleri (`ui/src/App.tsx`, `ui/src/lib.ts`)

| Adres | Ekran | Sekme başlığı | Dosya |
|---|---|---|---|
| `/` | Genel bakış ya da ilk kullanım | `Overview · Citefield` | `pages/Overview.tsx` |
| `/documents` | Belgeler | `Documents · …` | `pages/Documents.tsx` |
| `/documents?tab=review\|checked\|reading\|failed` | Süzülmüş liste; bilinmeyen değer `all` sayılır | aynı | aynı |
| `/d/:id` | İnceleme | `Review · …` | `pages/Review.tsx` |
| `/schemas` | Şema listesi | `Schemas · …` | `pages/Schemas.tsx` |
| `/schemas/:name` | Şema görünümü (ad: `[A-Za-z0-9_-]+`) | `<name> · …` | `pages/SchemaDetail.tsx` |
| `/schemas/:name?edit` | Şema düzenleyici | `<name> · …` | aynı |
| `/schemas/new` | Boş yeni şema | `New schema · …` | aynı |
| `/schemas/new?from=:name` | Var olan şemadan kopya; ad önerisi `<name>-custom` | aynı | aynı |
| `/settings` | Ayarlar | `Settings · …` | `pages/Settings.tsx` |
| başka her şey | "This page does not exist" + "Go to the overview" | `Not found · …` | `App.tsx` |
| `/docs` | FastAPI'nin OpenAPI sayfası (arayüz dışı, Ayarlar'dan yeni sekmede açılır) | | sunucu |

- Geçişler History API ile; Ctrl/Shift/Alt/orta tık tarayıcının kendi davranışında kalır. Geri/ileri çalışır.
- Sekme süzgeci geçmişe yeni kayıt eklemez (`replace`). Yol değişince sayfa başa kayar.
- Arama, şema süzgeci, sıralama, seçim, sayfa no ve yakınlaştırma URL'de **değildir**; yenilemede sıfırlanır.

## 3. Uygulama kabuğu (`components/AppShell.tsx`)

| İşlev | Davranış | Kaynak |
|---|---|---|
| Logo + "Citefield" | `/` adresine gider | |
| Menü | Overview · Documents · Needs review (`/documents?tab=review`) · *Configure:* Schemas · Settings; etkin öğe `aria-current="page"`. `/d/…` Documents'ı etkin yapar | |
| Needs review sayacı | `to_review > 0` olan belge sayısı; 0 ise gizli | `GET /api/documents` |
| Örnek durumu | "Worker running" / "Worker stopped" / "Connecting…" / "Server not reachable"; altında `provider · model` (`default`) | `GET /api/settings`; hatada 5 sn'de bir yeniden sorar |
| Dar ekran | Üst şerit + "Open navigation" ile çekmece, "Close navigation"; bağlantı seçilince kapanır | |
| "Skip to content" | Klavye odağında görünür, `#main`'e atlar | |
| Sayfa yüklenirken | İskelet (`aria-busy`); sayfalar ayrı parça olarak iner | `App.tsx` |
| Sayfa çökerse ya da parça dosyası yoksa (sürüm yükseltme sonrası) | "This page could not be shown: …" + **Reload**; menü ayakta kalır | `App.tsx` `PageBoundary` |

**Veri tazeleme:** belge listesi yalnız kuyrukta/okunan belge varken 1,5 sn'de bir; inceleme sayfası belge okunurken
1,5 sn'de bir sorulur. Başarısız istek bir kez yinelenir; pencere odağında yenileme yoktur (`App.tsx`, `queries.ts`).

## 4. Genel bakış (`pages/Overview.tsx`, `components/charts.tsx`)

Uçlar: `GET /api/documents`, `GET /api/stats?days=14&utc_offset=<dakika>` (günler kullanıcının saat dilimine göre
başlar; liste her tazelendiğinde istatistik de tazelenir).

| Bölüm | İçerik ve eylem |
|---|---|
| Başlık | "Upload documents" düğmesi (bkz. 5) |
| Waiting for you | Bekleyen değer sayısı, bekleyen belge sayısı, "N documents still being read" ipucu; **Start reviewing** → en eski bekleyen belge; en eski 4 belge (ad, şema, göreli zaman, "N values"); 4'ten fazlaysa "All N documents that need review" |
| Boş kuyruk | "Nothing waits for you." + "Go to documents" |
| Passed every check | `auto_share` yüzdesi (1 ondalık, veri yoksa "–"), toplam değer, dört durumun dağılım çubuğu ve sayıları |
| Reading time per document | `seconds_per_document`, tam saniye ya da "–" |
| Failed to read | Sayı → `/documents?tab=failed`, yoksa "None" |
| Documents per day | 14 günlük çubuklar; üzerine gelince gün + sayı; ekran okuyucu için tablo; "N documents in 14 days" |
| Why values went to review | `triggers` sayıları, çoktan aza (etiketler 12. bölümde); bir değer her denetim için bir kez sayılır, sonradan onaylananlar da dahil; boşsa "No value has been sent to review yet." |
| Recent documents | En yeni 6 belge (ad, şema, zaman, durum rozeti), "View all" |

**Durumlar:** yükleniyor (iskelet) · sunucuya ulaşılamadı (`citefield serve` ipucu) · yenilenemedi (veri kalır, not çıkar) ·
**ilk kullanım** (hiç belge yok): "Read your first document", yükleme düğmesi, dört adım (Upload, Read and check, Review
what is flagged, Export) ve dosyaların nerede saklanıp hangi sağlayıcıya gittiği (`GET /api/settings`: `data_dir`,
`provider`, `model`).

## 5. Yükleme penceresi (`components/UploadDialog.tsx`)

Genel bakış, ilk kullanım, Belgeler başlığı ve boş Belgeler listesinden açılır.

| İşlev | Davranış | Uç |
|---|---|---|
| Şema seçimi | Kullanılabilir şemalar (`error` taşıyanlar yok). Son seçim hatırlanır; silinmişse listedeki ilk şema. Altında alan/kural sayısı ve açıklama. Yükleme sürerken kilitli | `GET /api/schemas` |
| Dosya seçme | Sürükle-bırak ya da dosya seçici; çoklu; PDF, PNG, JPEG, TIFF, WebP | |
| Boyut denetimi | `max_upload_mb` (yoksa 25) üstü hiç gönderilmez: "Not uploaded: larger than 25 MB" | `GET /api/settings` |
| Dosya satırı | bekliyor (MB) · "Uploading…" · "Uploaded, reading now" · "Not uploaded: <neden>"; bekleyen ve reddedilen satır listeden çıkarılabilir | |
| Aynı dosya | "The same file was uploaded before." (yükleme yine de yapılır) | yanıttaki `duplicate_of` |
| Upload N files | Dosyalar sırayla gider; biri başarısız olursa diğerleri sürer, düğme başarısızları yeniden dener | `POST /api/documents` (`file`, `schema`) |
| Bitince | "Open document" (tek dosya → `/d/:id`) ya da "View documents"; "Done" | |
| Kapatma | Yükleme sürerken kapanmaz. Liste ve istatistik ancak kapanınca tazelenir (ilk belge, pencerenin açıldığı boş ekranı değiştirir) | |
| Hata | Şemalar yüklenemezse "The schemas could not be loaded: …" | |

## 6. Belgeler (`pages/Documents.tsx`)

Uç: `GET /api/documents` (en yeni üstte).

- **Durum süzgeci** (sayılarıyla): All · Needs review (`ready` ve `to_review>0`) · Checked (`ready` ve 0) · Reading
  (`queued`/`processing`) · Failed.
- **Arama:** dosya adında, büyük/küçük harf duyarsız. **Şema süzgeci:** "All schemas" + listede geçen şemalar.
- **Sıralama:** File, Values (bekleyen değer sayısı), Uploaded; başlığa tıklayınca yön değişir (`aria-sort`). Varsayılan:
  Uploaded, yeniden eskiye.

| Sütun | İçerik |
|---|---|
| Seçim kutusu | satır; başlıkta "Select all shown documents" (kısmi durum dahil, yalnız görünen satırlar) |
| File | ad (→ `/d/:id`), görsel/PDF simgesi, sayfa sayısı |
| Schema | `schema_name` |
| Status | Needs review · Checked · Queued · Reading · Failed |
| Values | hazırsa "N to review · M values" ya da "all checked · M values" + durum dağılım çubuğu; başarısızsa hata metni (tam hali `title`); okunuyorsa "Two reads, then the checks" |
| Uploaded | göreli zaman, tam tarih `title` |
| Actions (⋯) | Open · Export Excel/CSV/JSON (yalnız `ready`) · Read again (yalnız `failed`) · Delete |

- Dar ekranda tablo yerine aynı bilgi ve eylemlerle liste.
- **Seçim şeridi** (arama/şema süzgecinin yerine gelir): "N documents selected", Clear, "N documents not ready, not
  exported", **Export selected** (Excel/CSV/JSON; hazır olan yoksa kapalı), **Delete**. Yalnız görünen seçili satırlar sayılır.
- Altta "N documents" ya da "X of N documents".

| Eylem | Uç |
|---|---|
| Tek belge dışa aktarma | `GET /api/documents/:id/export?format=xlsx\|csv\|json` |
| Toplu dışa aktarma | `GET /api/export?ids=a,b&format=…` |
| Yeniden okuma | `POST /api/documents/:id/retry` |
| Silme (tek/çok) | `DELETE /api/documents/:id`; 404 silinmiş sayılır. Bir kısmı başarısızsa pencere yalnız onlar için açık kalır: "X of N deleted, then: …" |

**Durumlar:** iskelet · "Could not load documents: …" · "No documents yet" + yükleme · "Nothing matches" (review
sekmesine özel metin; arama/şema varsa "Clear the search") · "Could not refresh the list: …" · "Could not queue the
document again: …".

## 7. İnceleme (`pages/Review.tsx`)

Uçlar: `GET /api/documents/:id`, `GET /api/schemas/:name` (bulunamayan alanlar için), `GET /api/documents` (kuyruk).

### 7.1 Başlık
- Kırıntı "Documents", dosya adı, durum rozeti; geniş ekranda Schema, sayfa sayısı, "Read by <model>".
- **Önceki / sonraki incelenecek belge** (`[` `]`): yükleme zamanına göre, uçta başa döner; yoksa kapalı.
- Kısayollar (`?`), "More actions": Read again (yalnız `failed`), Delete document (onaylı; sonra `/documents`).
- **Export** (yalnız `ready`): Excel "fields and line items sheets" · CSV "one row per value" · JSON "with boxes and
  checks". Seçimden sonra menü kapanır.
- **Engel özeti:** "N of M values need review" + her denetim için sayılı düğme (ilk ilgili değeri seçer, Values
  sekmesine geçer). Hepsi bitince "All M values checked" + "Next to review: <ad>" ya da "No other document waits for review."

### 7.2 Belge hazır değilken
- `queued`/`processing`: "Reading the document", dört adımlık açıklama; kendiliğinden güncellenir.
- `failed`: hata metni, açıklama, **Read again**, **Open settings**; "Could not queue it: …".
- Açılamadı: "Could not open this document: …" + "Back to documents".

### 7.3 Sayfa görüntüsü (`components/PageViewer.tsx`, `components/LeaderLine.tsx`)
| İşlev | Davranış | Uç |
|---|---|---|
| Sayfa resmi | Kutular sayfa pikseli koordinatında üstüne çizilir | `GET /api/documents/:id/pages/:n.png` (1'den başlar) |
| Sayfa gezinme | Çok sayfada Previous/Next page, "Page X of Y". Kutulu etkin alan varken sayfa değişirse seçim bırakılır | |
| Kaynak rozeti | "Text layer" (`pdf`) ya da "OCR" (`ocr`) | |
| Yakınlaştırma | %100, %150, %200, %300 | |
| Kutular | Duruma göre ayrışır (Needs review / Checked / Corrected göstergesi); tıklayınca alanı seçer; ipucu `alan: değer` | |
| Etkin kutu | Vurgulu; görünür alana kaydırılır (azaltılmış harekette anında) | |
| Bağlantı çizgisi | Etkin satırdan kutusuna; ikisi de görünür ve yan yanaysa (Values sekmesinde) | |
| Resim yüklenemedi | "The image of this page could not be loaded. Reload to try again." | |

### 7.4 Values sekmesi (`components/FieldPanel.tsx`)
- Sıra (klavye de bunu izler, `lib.ts` `orderFields`): Needs review → Document → Line items (Item N) → **Not found on the
  document** (şemada olup hiç okunmayan alan adları).
- Sayfa açılınca ilk değer etkindir. Satır: etiket, ham alan adı, kalem no, durum rozeti, değer; "read as ~~eski~~";
  boş değer "Empty: not on the document"; gerekçeler (incelemede ya da etkinken); kutu yoksa "No box on the page. Fix it with the words it was read from."

| Eylem | Davranış | Uç (`PATCH /api/documents/:id/fields/:fid`) |
|---|---|---|
| Approve (`a`) | Yalnız `review` ve `auto` için; sonra bekleyen ilk değere geçer | `{approve: true, version}` |
| Edit value (`e`) | Kutu değerle açılır; Enter/Save kaydeder, Esc/Cancel taslağı unutur; boş kayıt "belgede yok" demektir | `{value, version}` |
| Fix box (`c`) | Sayfadaki kelimeler seçilebilir olur, bugünkü kanıt seçili gelir; fare ya da Tab + Boşluk; başka sayfaya geçilebilir; Enter/"Save box" (en az bir kelime), Esc/Cancel; `c` tekrar basılınca kapanır | `{word_ids, version}`; kelimeler `GET /api/documents/:id/words?page=n` |

Kelimeler yüklenirken "Loading the words of this page…", yüklenemezse "The words of this page could not be loaded: …".
Kayıt hatası "Could not save: …" (409 dahil) ve belge yeniden istenir. Yenileme hatası "Could not refresh: …".

### 7.5 Line items sekmesi (`components/LineItems.tsx`)
Kalem başına satır, alan başına sütun; hücre tıklanınca alan seçilir ve kutusu görünür. İncelenecek ve düzeltilmiş hücre
ayrışır; aynı kalemde iki değer varsa ikisi de görünür; sayılar sağa yaslı; eksik hücre "–". Boş: "This document has no line items."

### 7.6 Checks sekmesi
- **Arithmetic:** her kural için Holds / Fails / Skipped + ayrıntı (Skipped nedeni: "not read: …"); düşen kural varsa
  açıklama; kural yoksa "This schema has no arithmetic rules." Sekme sayacı: düşen kural sayısı, yoksa kural sayısı.
- **Possibly missed:** yalnız ikinci okumanın gördüğü değerler.
- **Document:** yüklenme tarihi, şema, model, sayfa başına kaynak.

## 8. Klavye kısayolları (`pages/Review.tsx`, liste `components/ShortcutsDialog.tsx`)

`j` sonraki değer · `k` önceki değer · `a` onayla · `e` düzenle · `c` kutuyu düzelt · `Enter` kaydet · `Esc` vazgeç ·
`]` sonraki belge · `[` önceki belge · `?` bu liste.

Girdi alanı, pencere ya da menü odaktayken çalışmaz. Ctrl/Alt/Meta ile basılırsa yok sayılır; **AltGr istisnadır** (Türkçe
Q'da `[` `]` böyle yazılır). Liste Ayarlar'da da görünür.

## 9. Şemalar (`pages/Schemas.tsx`, `pages/SchemaDetail.tsx`)

**Liste** (`GET /api/schemas`, `GET /api/stats?days=90`): ad, Bundled/Custom, bozuk dosyada hata metni, açıklama, ilk 6 alan
+ "+N more", alan/kural/belge sayısı, kalem grupları; **New schema**. Durumlar: iskelet, hata, "No schemas".

**Görünüm** (`GET /api/schemas/:name`): alan tablosu (Name, Kind, Line items + anchor, Check, What the model looks for),
kurallar cümle olarak, "As JSON". Hazır şema: salt okunur, **Duplicate as custom**. Özel şema: **Edit schema**, **Delete**
(onaylı, `DELETE /api/schemas/:name`). 404 "Schema not found", bozuk dosya (422) "Schema not available", "See all schemas".

**Düzenleyici** (`PUT /api/schemas/:name`, yenide `?create=true`; ad doluysa 409):

| Girdi | Kural |
|---|---|
| Name | harf, rakam, `_`, `-`, en çok 64; var olan şemada değişmez |
| Description | belgenin türü, modele gider |
| Alan satırı | yukarı/aşağı taşı, Name, Kind (`text amount count date id`), Group, Anchor (grup yoksa kapalı), Check (`iban luhn tckn vkn`), Description, kaldır (son alan kalkmaz); **Add field** |
| Kural ekleme | "Line items add up" (`sum`: of, equals, fallback) · "Terms add up to a total" (`add`: terms, minus, equals) · "Quantity × price" (`product`: factors, equals). Yalnız Amount/Count alanları; sayısal alan yoksa kapalı ve nedeni yazılı |
| Ad değişikliği | Alan adı değişince kurallar izler (yeni ad boş ya da başka alanınki değilse) |
| Editor / JSON | İki görünüm; JSON okunamazsa ya da biçimi yanlışsa nedeni yazılır, forma dönülmez |
| Save schema | Sorun listesi ilk kaydetme denemesinden sonra çıkar: adsız şema, geçersiz ad, yinelenen alan, adsız alan, eksik kural, listede olmayan alanı kullanan kural, grupta tek anchor olmaması. Sunucu reddi: "The server did not accept the schema: …" |
| Cancel | kaydetmeden döner |

## 10. Ayarlar (`pages/Settings.tsx`, `GET /api/settings`)

Salt okunur; değerler sunucu açılırken ortam değişkenlerinden gelir.

- **Appearance:** System / Light / Dark (yalnız bu tarayıcıda; System işletim sistemini canlı izler).
- **Model provider:** Provider, Model, Problem (`provider_error`, varsa), Base URL (varsa; kullanıcı/parola/sorgu
  gösterilmez), API key Set / Not set (anahtar **asla** gelmez), Background worker Running / Stopped, örnek komut.
- **Instance:** Version, Data directory, Custom schemas klasörü, kabul edilen türler ve sınır, Access "Single user".
- **Keyboard shortcuts**, **About** (AGPL-3.0, `/docs` bağlantısı). Durumlar: iskelet, "Could not load the settings: …".

## 11. Tarayıcıda saklananlar

| Anahtar | İçerik |
|---|---|
| `citefield-theme` | `light` / `dark`; System için silinir. `ui/index.html` ilk boyamadan önce okur |
| `citefield.upload.schema` | son yükleme şeması |

Depolama kapalıysa ikisi de sessizce yalnız o sayfa için geçerlidir.

## 12. Etiketler (`ui/src/format.ts`)

| Değer | Etiket |
|---|---|
| alan: `review` `auto` `approved` `corrected` | Needs review · Auto-approved · Approved · Corrected |
| belge: `queued` `processing` `ready` `failed` | Queued · Reading · (Needs review / Checked) · Failed |
| `second_read` | Second read disagrees |
| `rule` | Arithmetic or check digit fails |
| `citation` | Citation incomplete |
| `confidence` | Model unsure |
| `collision` | One value, two roles |
| `line_item` | Line item unclear |

Bildirim balonu (toast) yoktur; her sonuç kendi yerinde, hata metinleri `role="alert"` ya da canlı bölgede görünür.

## 13. Dışa aktarma biçimleri (`src/citefield/export.py`)

- **Excel:** `fields` (field, value, item, status, page, x0, y0, x1, y1, reasons) ve kalem varsa `items` (kalem başına satır).
- **CSV:** aynı sütunlar, BOM'lu UTF-8. **JSON:** ayrıca `extracted_value`, `pages`, `rules`, `possibly_missed`, `model`.
- Toplu dosyada satırlar `document` ve `filename` ile başlar; JSON bir listedir.

## 14. Ortam değişkeni ya da bayrakla açılan yollar

| Ayar | Arayüze etkisi |
|---|---|
| `CITEFIELD_PROVIDER` / `--provider` | Sağlayıcı: `anthropic` (varsayılan), `openai`, `ollama`, `claude-code` (geliştirme) |
| `CITEFIELD_MODEL` / `--model`, `CITEFIELD_BASE_URL` | Ayarlar ve kenar durumunda görünür |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | Ayarlar'da yalnız var/yok |
| `CITEFIELD_DATA` / `--data` | Veri klasörü; Ayarlar ve ilk kullanım ekranı |
| `CITEFIELD_MAX_PAGES` | Sayfa sınırı (50); aşan belge `failed` olur |
| `CITEFIELD_ALLOWED_HOSTS` | Başka ad ile açılınca 421; listedeki ada izin verir |
| `--host`, `--port` | Varsayılan `127.0.0.1:8484` |
| Arayüz derlenmemişse | `/` 503 ve nasıl derleneceği (düz metin) |
| `npm run dev` | Vite, `/api` isteklerini 8484'e yollar (`ui/vite.config.ts`) |
| `python tests/demo_server.py <port>` | Uydurma üç belgeyle ekran görüntüsü örneği |
| `python tests/e2e_server.py <port>`, `E2E_PORT` | Playwright'ın sahte modelli uygulaması |

Arayüzün kullanmadığı uç: `GET /api/health` (`api.ts` içinde tanımlı; izleme ve testler kullanır).

## 15. Testlerin tutunduğu noktalar

`ui/e2e/*.spec.ts` erişilebilir adlarla (rol + ad) ve şu özniteliklerle çalışır: `data-field-id` (değer satırı),
`data-box-id` (kutu), `data-page-scroller`, `data-field-scroller`. Yeni arayüzde testler işlevi sınamaya devam etmeli;
metin değişirse testin beklediği ad değişir, sınadığı davranış değişmez.
