<p align="center"><img src="web/assets/about-banner.jpg" width="100%" alt="OpenGuitarTAB"></p>

<p align="center">一個讓每個人都能免費找譜、編譜、分享吉他TAB譜的平台。</p>

<p align="center">
<a href="https://openguitartab.vercel.app/">開啟網站</a>　·　
<a href="https://github.com/tp6xu4jo3/OpenGuitarTAB/releases/latest">Windows下載與安裝說明</a>
</p>

## 關於OpenGuitarTAB

我們希望每個想彈吉他的人，都能免費找到適合自己的譜，也能把自己的彈法分享給下一位想學這首歌的人。

在OpenGuitarTAB，你可以從空白譜開始創作，把自己編寫的TAB譜上傳到「公共樂譜庫」，讓其他人試聽、收藏和練習。你也可以把別人分享的譜存進「我的樂譜庫」，再依自己的程度和習慣調整節奏與指法，保留適合自己的版本。

網站版和Windows電腦版都能編輯與分享曲譜。電腦版另提供本地樂譜庫和**OpenGuitarTAB AI**，讓你用AI輔助創作吉他TAB譜。目前AI編譜**僅支援鋼琴獨奏音源**，你可以從一段鋼琴錄音開始，讓AI辨識音符、編配成吉他TAB譜，再邊聽邊修改。

## 編輯與播放

- **開始編譜**　新增空白曲譜，填寫曲名與藝人，設定速度、拍號及移調夾位置。
- **試聽**　在編輯器裡播放曲譜，邊聽邊調整節奏與指法。
- **不同編配**　同一首歌可以保留多個版本，用譜名區分完整編配、簡化版或其他彈法。儲存時可設定1至10級的難度。

## 線上樂譜庫

- **公共樂譜庫**　依歌曲、藝人或專輯找譜。打開曲譜預覽，登入後按「儲存」，就能在「我的樂譜庫」繼續編輯。
- **我的樂譜庫**　使用Google帳號登入，個人曲譜保存在自己的Google Drive。從「儲存」視窗可下載曲譜，或選擇「上傳公共樂譜」與其他人分享。
- **電腦版**　從側邊欄開啟線上曲庫，使用與網站相同的帳號。要回到電腦上的曲譜，切換到「本地區」。

## 本地樂譜庫（Windows）

曲譜依「藝人 → 曲名 → 譜名」分層存成JSON檔。備份時可複製整個 `Library` 資料夾。從本地曲庫刪除的曲譜會移到Windows資源回收筒。

## OpenGuitarTAB AI編譜（Windows）

1. 開啟「AI編譜」，首次使用先按「下載AI模組」。程式會列出可沿用的本機元件及需要下載的項目。
2. 匯入**鋼琴獨奏錄音**。程式先辨識鋼琴音符，再編配成吉他TAB譜。請選用清晰、沒有其他樂器或人聲的錄音。
3. 試聽結果，檢查旋律、節奏與指法。想下次接著修改，請在關閉視窗前按「另存專案」，暫存內容會在關閉時清除。

## 授權與隱私權

本專案也用於研究AI音樂轉譜與吉他編配。OpenGuitarTAB可免費使用，限個人非商業使用與學術研究。請只匯入、轉譜或分享自己創作或已取得相應授權的內容。

請參閱[授權條款與第三方元件](https://openguitartab.vercel.app/about.html#license)及[隱私權政策](https://openguitartab.vercel.app/privacy.html)。電腦版的授權全文隨程式附上，可從左下角「關於」查看。

## 網站開發

網站原始碼位於 [web/](web/)。在該目錄執行 `npm run build`，輸出至 `web/dist/`。Vercel專案根目錄設為 `web`，建置指令為 `npm run build`，輸出目錄為 `dist`。

Google OAuth與Drive憑證只透過伺服器環境變數設定。請勿提交金鑰、更新權杖、私人曲譜或使用者資料。
