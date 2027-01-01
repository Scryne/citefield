---
proje: Citefield
created: 2026-10-24
type: roadmap
status: aktif
---
# Citefield — Roadmap

Durum sütunu session-start hook'u tarafından otomatik okunur — format bozulmasın:
⏳ Bekliyor / 🔄 Devam Ediyor / ✅ Tamamlandı / ⛔ Engelli.

| Faz | Adı | Durum | Bitti Kriteri |
| --- | --- | --- | --- |
| 1 | İskelet ve sağlık | ✅ Tamamlandı | `citefield` paketi (uv) + `ui/` iskeleti; CI (ruff + mypy + pytest + ui build) master'da yeşil; `.github/dependabot.yml` (uv + npm); `config/models.toml`; spike ölçeri `citefield.eval`'e taşındı ve bozuk çıktı sınaması testte geçiyor |
| 2 | Okuma katmanı | ✅ Tamamlandı | PDF (metin katmanlı + taranmış) ve görselden sayfa görüntüsü + kimlikli kelimeler; CORD'da S1'in OCR kapsaması (%91,6 ± 1) yeniden üretildi; metin katmanı yolu sentetik PDF'te OCR yoluna karşı ölçüldü |
| 3 | Çıkarım ve kanıt | ✅ Tamamlandı | Sağlayıcı arayüzü (Anthropic + OpenAI-uyumlu/Ollama); okuma 1 + okuma 2 + alıntı doğrulama + tip kapısı (K-Satır ölçülüp çıkarıldı); `citefield eval` S1 sayılarını (CORD değer ≥ %90, konum ≥ %95; FATURA ≥ %98/98) yeniden üretiyor; belge başı token/$ raporda |
| 4 | Doğrulama ve inceleme kararı | ✅ Tamamlandı | Kurallar (satır toplamı, ara toplam + vergi = toplam, tarih/para biçimi, VKN/TCKN/IBAN sağlama) + 5 inceleme tetiği; eval'da yakalama oranı ve otomatik onay payı raporlanıyor; otomatik onaylanan yanlışlar listeleniyor |
| 5 | Depolama, API, dışa aktarım | ✅ Tamamlandı | SQLite + Alembic; REST (yükle, durum, alanlar, düzelt/onayla, dışa aktar); JSON/CSV/XLSX; `citefield extract` CLI; API testleri gerçek bir belgeyi uçtan uca geçiriyor |
| 6 | İnceleme arayüzü | ✅ Tamamlandı | `DESIGN.md` dolu ve lint'ten geçti; yan yana belge/alanlar, kutu vurgusu, gerekçeli kuyruk, düzelt/kutu yeniden seç/onayla, klavye kısayolları; Playwright uçtan uca testi + `gorsel-dogrulama` dört genişlikte temiz |
| 7 | Paketleme ve ölçüm yayını | ✅ Tamamlandı | `uvx citefield serve` ve `docker compose up` temiz makinede tek komutla açılıyor; README İngilizce, ölçüm tablosu `citefield eval` çıktısından üretiliyor; demo GIF açık veri belgesiyle; `yayin-oncesi` çıkış 0 |
| 7.5 | Kurumsal arayüz (v2) | ✅ Tamamlandı | Tüm ekranlar: genel bakış, belgeler, inceleme, şemalar (oluştur/düzenle), ayarlar, 404; açık + koyu tema; e2e testleri gerçek uygulamada yeşil; `gorsel-dogrulama` tüm rotalar 0 sorun |
| 8 | Gerçek kullanım | ⏳ Bekliyor | Repo public + PyPI yayını (Scryne onayıyla); lansman gönderileri; ≥ 3 dış kişinin kendi belgesiyle çalıştırdığına dair kanıt; bulgular roadmap'e işlendi |

## Faz Detayları

Faz 1 ve son faz şablonla gelir: biri projenin sessizce çürümesini engeller (2026-09 denetiminde
7 vitrin projesinin 6'sında CI aylarca kırmızıydı, iki projenin LLM modeli emekliye ayrılmıştı), öbürü
"bitti"yi kullanıma bağlar. Aradaki fazlar projeye özeldir.

### Faz 1: İskelet ve sağlık
- **İşler:**
  - `pyproject.toml` (uv, src düzeni).
  - ruff, mypy, pytest.
  - `ui/`: Vite + React + TS iskeleti.
  - GitHub Actions.
  - Dependabot.
  - `config/models.toml`.
  - `citefield.eval`: S1/S2 ölçeri ve eşdeğerlik kuralı (`olc.py`, `s1_yeniden.py`, `guven.esdeger`). Yapı spike'tan kopyalanmaz, ölçülmüş kurallar taşınır. Ölçer sınaması (`olcer_sinama.py`) test olur.
- **Bitti Kriteri:** tabloda.
- **Notlar:** ✅ 2026-10-24 (`66049e4`, CI run 40112951389 iki iş yeşil). Ölçer sınaması ilk halinde bir mutasyonu kaçırdı (bir tahmin iki etikete sayılabiliyordu); test eklendi, dört mutasyon da yakalanıyor. Sağlık nöbeti (`saglik.py`) yalnız Jev ve NIM model kimliklerini deniyor; Anthropic/Ollama kimlikleri `config/models.toml`'da ama nöbet bunları denemiyor (açık). Makinede ANTHROPIC_API_KEY yok: ölçümler `claude-code` sağlayıcısıyla (Claude Code oturumu) koşar.

### Faz 2: Okuma katmanı
- **İşler:**
  - `Word` modeli: id, metin, kutu, satır, sayfa, kaynak, güven.
  - pypdfium2 ile render (2×) ve metin katmanından kelime.
  - RapidOCR (`return_word_box`).
  - Satır gruplama.
  - Önbellek: belge hash'iyle.
- **Bitti Kriteri:** tabloda.
- **Notlar:** ✅ 2026-10-24. Kapsama `citefield.eval.coverage` ile S1'in birebir aynısı: CORD 349/381 = %91,6, FATURA 409/414 = %98,8. Metin katmanı (`citefield.eval.textlayer`, 30 sentetik PDF, 5.461 kelime): bulma %100, konum %100, 0,09 sn/sayfa; aynı sayfalarda OCR %98,2 / %97,7, 2,98 sn/sayfa → metin katmanı varsa o kullanılır. FATURA'da kelime kutusu yok (blok düzeyi), bu yüzden PDF'ler kelime konumu bilinerek üretildi. Satır gruplama OCR'da da dikey merkezle yapılıyor: RapidOCR tespit kutusu bir basılı satırı bölüyor (kalem adı ve fiyat ayrı), K-Satır basılı satıra ihtiyaç duyar. Döndürülmüş PDF sayfası v1'de OCR'a gider. Testler mutasyonla sınandı (9 mutasyon, hepsi yakalanıyor).

### Faz 3: Çıkarım ve kanıt
- **İşler:**
  - Şema biçimi (tipli, açıklamalı; K-Şema) ve hazır şablonlar `receipt`, `invoice`.
  - İstem: S1 C yolu ve S2/S3 dersleri.
  - Sağlayıcılar.
  - JSON ayıklama (`raw_decode`).
  - Alıntı doğrulama, K-Satır, tip kapısı.
  - Eval bağdaştırıcıları: CORD, FATURA, sentetik fiş.
- **Bitti Kriteri:** tabloda. K-Satır'ın yerel kolda CORD konumunu %87'den nereye taşıdığı raporlanır (eşik yok, ölçüm).
- **Notlar:** ✅ 2026-10-24. `citefield.eval.run`, claude-code sağlayıcısı, okumalar önbellekte (`.veri/cache/reads`). Sonnet: CORD 25 değer %91,9 / konum %96,8; FATURA 30 %100 / %100 (S1: %91,9 / %97,2, %100 / %100). Haiku 5.5: CORD %97,1 / %91,7, FATURA %100 / %100. API tahmini (görsel token formülü, iki okuma): Sonnet ~0,02 $/belge, Haiku ~0,001 $/belge. **K-Satır çürütüldü**: konumu Sonnet'te %96,8 → %92,0, Haiku'da %91,7 → %87,5 düşürdü, hiç yanlış yakalamadı. Nedenler: adet/fiyat kalem adının üstünde de basılıyor (cord-008), fotoğraf eğikliği satır gruplamayı bozuyor (cord-024). Kod kaldırıldı. Yerel modelin %87 konum açığı açık kalıyor. Açık: Anthropic sağlayıcısı (structured outputs + görsel) gerçek anahtarla denenmedi (anahtar Scryne onayında); bir `claude -p` çağrısı bir kez anlık hata verdi, yeniden koşuda geçti (önbellek sayesinde kayıp yok).

### Faz 4: Doğrulama ve inceleme kararı
- **İşler:**
  - Kural motoru (alan ve grup kuralları, şemada tanımlı).
  - İkinci okuma eşleştirmesi (eşdeğerlik).
  - Alıntı çakışması.
  - Model güveni eşiği.
  - Karar ve gerekçe listesi.
- **Bitti Kriteri:** tabloda. Bu fazda önceden kayıtlı bir hedef konmaz (S2'den ders: etiket gürültüsü ölçümü bozar). Sayılar olduğu gibi yayımlanır, otomatik onaylanan her yanlış elle sınıflandırılır.
- **Notlar:** ✅ 2026-10-24. Ölçüm (otomatik onay payı, onaylananlarda hata, yanlışlardan incelemeye giden): Sonnet CORD %77,9 · %2,4 · 7/12; Haiku CORD %71,0 · %0,5 · 3/4; Sonnet FATURA %96,3 · %3,2 · 1/6; Haiku FATURA %86,3 · %2,8 · 9/13. Otomatik onaylanan yanlışların elle sınıfı: FATURA'dakilerin hepsi etiketsiz ama basılı değer (FATURA etiketleri eksiksiz değil); CORD Sonnet 5 gerçek (cord-022 alt kalem → ana kalem rol karışıklığı ×4 ve '.5' → '5', cord-002 '50%' düşmüş), Haiku 1 gerçek (cord-002). Tetik isabeti: ikinci okuma en kesin (Sonnet CORD 4 yanlış / 1 doğru), model güveni geniş ama gürültülü (7 / 35), alıntı tetiği yalnız doğrularda (12), kural 1 / 16. Düzeltmeler ölçümden sonra: OCR'ın etiketle birleştirdiği kelime ('Change:9,000') alıntı sayılır; vergi dahil kalem toplamı genel toplamı tutarsa kural geçer (CORD); FATURA'da 'ara toplam + vergi = toplam' kuralı kaldırıldı (indirim satırı şemada yok). Bunlar aynı verideki post-hoc ayarlar: Faz 7'de ayrı bir belge diliminde (CORD 25–50) yeniden ölçülmeden README'ye girmez. VKN sağlama hanesi yayımlanmış bir VKN'yle doğrulanmadı.

### Faz 5: Depolama, API, dışa aktarım
- **İşler:**
  - SQLAlchemy modelleri: belge, sayfa, kelime, alan, karar, düzeltme kaydı.
  - Süreç içi iş kuyruğu.
  - FastAPI uçları.
  - Dışa aktarım.
  - CLI.
- **Bitti Kriteri:** tabloda.
- **Notlar:** ✅ 2026-10-24. SQLite (WAL) + Alembic `0001`, süreç içi işçi (kilitlenme sonrası `processing` → kuyruk), FastAPI: yükle / liste / belge / sayfa PNG / kelimeler / alan düzelt-yeniden alıntıla-onayla / dışa aktar / sil; JSON, CSV (formül enjeksiyonu nötr, işaretli sayı korunur), XLSX (alanlar + kalemler sayfası). `citefield extract|serve|eval`. 10 API testi gerçek PDF'le (model sahte), 7 mutasyon yakalandı. Canlı koşu (`serve` + claude-code, FATURA faturası) iki sorun gösterdi, düzeltildi: fatura/fiş şablonunda belge indirimi yoktu (kural haksız düşüyordu); alıntı çakışması '$' sembolünü '$33.10' fiyatıyla çakışma sayıyordu → artık yalnız aynı değer iki rolde. Aynı faturada kuralın hâlâ düşmesi belgenin kendi tutarsızlığı (239,53 ≠ 238,81). Kimlik doğrulama yok: `serve` 127.0.0.1'e bağlanır, README'de yazılacak.

### Faz 6: İnceleme arayüzü
- **İşler:**
  - `frontend-sistemi` yüklenir, `DESIGN.md` doldurulur.
  - Belge görüntüleyici: sayfa PNG + SVG kutular, yakınlaştırma.
  - Alan listesi ve kuyruk.
  - Düzeltme: değeri yaz ya da belgede kelimeleri seçerek kutuyu yeniden bağla.
  - Onay.
  - Dışa aktarım düğmesi.
- **Bitti Kriteri:** tabloda.
- **Notlar:** ✅ 2026-10-24. DESIGN.md dolu (designmd lint 0 hata/0 uyarı): koyu çalışma alanı + beyaz kağıt, tek vurgu çivit (alıntı), durum renkleri kehribar/yeşil/camgöbeği, IBM Plex Sans/Mono paketli (CDN yok). React 19 + Vite 8 + Tailwind 4 + Base UI (silme onayı, dışa aktarma menüsü) + TanStack Query; derlenmiş arayüz `src/citefield/web`'e çıkar, FastAPI servis eder. Playwright uçtan uca testi (gerçek uygulama, sahte model): onay, düzelt, kutuyu yeniden seç, dışa aktar, sil. Test iki gerçek hata yakaladı: Enter'ın sentetik tıklaması satıra kabarıp formu kapatıyordu (düzeltme kaydedilmiyordu); onaydan sonra seçim kuyruğun sonuna kalıyordu (artık sıradaki inceleme alanına geçiyor). `gorsel-dogrulama` 3 rota × 4 genişlik, 0 sorun. Bilinen sınır: kutuyu yeniden seçme yalnız fareyle (SVG kelimeleri klavyeyle seçilemiyor); değer düzeltme klavyeyle tam.

### Faz 7: Paketleme ve ölçüm yayını
- **İşler:**
  - Tek Docker imajı ve compose.
  - PyPI paket meta verisi.
  - README: ne yapar, kurulum, ölçüm tablosu, sınırlar (Türkçe/el yazısı ölçülmedi, yerel mod konum açığı).
  - Demo.
  - `yayin-oncesi`.
- **Bitti Kriteri:** tabloda.
- **Notlar:** ✅ 2026-10-24. Ayrılmış dilim (ayar sırasında hiç bakılmamış) Sonnet: CORD 25–49 değer %88,7 / konum %96,3, otomatik onay %77,3, onaylananlarda hata %0,8 (2 gerçek: iki satıra yayılan ürün adı ilk satırda kesilmiş), yanlışların 10/12'si incelemede; FATURA şablon 31–50 %100 / %100, otomatik onaylı 5 'yanlış'ın hepsi basılı ama etiketsiz değer. Faz 4'ün post-hoc ayarları yeni veride tuttu. README tablosu `citefield.eval.table` ile raporlardan üretiliyor. Haiku'nun ayrılmış dilimi bellek baskısıyla durduruldu, yarım (README'de Haiku sayısı 'ayar dilimi' diye etiketli). Docker tek imaj (1,66 GB) konteynerde API+arayüz+OCR doğrulandı; `docker compose config` geçerli; wheel (arayüz dahil) `uvx --isolated` ile `citefield serve` açtı. Demo GIF yerine ekran görüntüsü (sentetik FATURA faturası). `yayin-oncesi` ağaç taraması 0 bulgu. Geçmişte: commit e-postası (kişisel) ve eski test numaraları → public'ten önce geçmiş temizliği Scryne kararı (Faz 8). Commit kimliği artık noreply.

### Faz 7.5: Kurumsal arayüz (v2)
- **İstek (2026-10-24, Scryne):** "projenin tamamlanmış şekilde kurumsal ve profesyonel bir frontendini yap… tüm ekranları… örnek frontendler bulabilirsin proje özelinde."
- **İşler:**
  - Örnek IDP arayüzleri araştırması (Rossum, Mindee, Docsumo, Extend, Sensible, Unstract, Reducto, A2I).
  - DESIGN.md baştan: açık tema ana kimlik, koyu tema ikinci tema.
  - Backend uçları: `/api/stats`, `/api/settings` (anahtar asla, yalnız "var mı"), şema oku/kaydet/sil, `retry`, çoklu dışa aktarım; özetlere durum sayıları.
  - Ekranlar: uygulama kabuğu (lacivert kenar çubuğu, mobil çekmece), genel bakış, belgeler, inceleme, şema listesi/detay/düzenleyici, ayarlar, 404.
- **Bitti Kriteri:** tabloda.
- **Notlar:** ✅ 2026-10-24. Araştırmadan alınanlar adıyla: engel özeti şeridi (Rossum "automation blockers"), satır kalemi ızgarası (Docsumo/Rossum), bulunamayan şema alanlarını boş göstermek (AWS A2I), editör/JSON geçişi (Sensible), başarısız belgeyi yeniden okuma (Mindee "Rerun"). Görsel stil belgelerden doğrulanamadı; palet `ui-ux-pro-max` (kurumsal güven: lacivert + tek mavi vurgu, "AI mor gradyan"dan kaçın). Eski koyu çivit/glow kimliği bu yüzden bırakıldı; global glassmorphism varsayılanından DESIGN.md ile çıkıldı. Durum üçlüsü dataviz doğrulayıcısından geçti: ilk camgöbeği 'düzeltildi' yeşilden 10,8 ΔE uzaktaydı (normal görüşte bile ayırt edilmez), mora alındı. Sayfa kutuları iki temada da açık ton (kağıt beyaz). Testlerin yakaladığı gerçek hatalar: yükleme penceresinde dosya seçiciyle seçilen dosyalar hiç eklenmiyordu (canlı FileList, input sıfırlanınca boşalıyordu); 390 px'te `sr-only` başlık metni kaydırma kutusundan kaçıp sayfayı 339 px taşırıyordu; tablo `max-w-0` hilesiyle dosya adı sütunu sıfıra çöküyordu (telefonda artık liste). Base UI sekmelerinde seçili öznitelik `data-active` (`data-selected` değil). 88 Python testi (yeni uçlar 5 test), 6 Playwright testi. Ekran görüntüleri açık veriden (CORD/FATURA), değerlendirme önbelleğindeki okumalarla: canlı model çağrısı yok.

### Faz 8: Gerçek kullanım
- **Hazırlık (2026-10-26, denetim):** paket PyPI'ya hazır: `uv build` wheel + sdist, `twine check` geçti, temiz ortama
  kurulan wheel'de `citefield serve` arayüzü ve API'yi sundu. pyproject'e yazar (Scryne), anahtar kelime, sınıflandırıcı ve
  bağlantılar eklendi. `.github/workflows/release.yml`: `v*` etiketi → arayüzü derle, sürüm = etiket kontrolü, wheel'de
  arayüz kontrolü, twine, PyPI trusted publishing. Yayın günü: pypi.org'da trusted publisher tanımla, `git tag v0.1.0`.
- **İşler:**
  - Scryne onayıyla: repo public, PyPI yayını, lansman (Show HN, r/selfhosted, ilgili topluluklar).
  - Gelen issue'lara cevap.
  - İlk 3 dış kullanıcının kanıtı.
- **Bitti Kriteri:** tabloda.
- **2026-11-25 (yayına hazır turu):** repo artık public (10-27 temiz geçmişle taşındı). Yerel modelle ilk gerçek veri
  denemesi dört kusur buldu ve kapattı (Ollama penceresi, düşünme kipi, boş cevabın "hazır" görünmesi, servis bedeli);
  ayrıntı `DURUM.md`. Kalan: PyPI trusted publisher + `v0.1.0` etiketi, lansman, 3 dış kullanıcı (hepsi Scryne'da).
- **2027-01-01 (kod denetimi):** bulgular ve kanıtları `docs/denetim-2027-01-01.md`. PyPI'daki `citefield` adı artık
  başkasının; yayından önce yeni dağıtım adı gerekiyor (Scryne kararı). Arayüz yeniden yazımı için
  `docs/arayuz-islev-envanteri.md` hazır.
- **Notlar:** 2026-10-24 Scryne kararı: repo şimdilik private, geçmişteki kişisel commit e-postasına dokunulmuyor (public'ten önce temizlik zorunlu: temiz geçmişle yeniden açma ya da filter-repo); Anthropic API canlı denemesi yapılmadı (README'de not); public/PyPI/lansman/Haiku ayrılmış ölçümü için onay yok, bekliyor.
