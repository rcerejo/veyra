# Importing files

In Settings, choose one SQLite database, or up to 20 CSV and Excel (`.xlsx`) files together. The limit is 100 MB for each upload.

Files chosen together become one database, with a table for each file or sheet. The first row must hold column names. They are stored in lower case with underscores: `Order Date` becomes `order_date`.

## What is worked out, and what is not

- **Numbers and money** become numbers. `$1,200.50` becomes 1200.5. A column that mixes currencies stays text.
- **References** with leading zeros or more than 15 digits stay text, so they are not changed.
- **Dates** such as 13/02/2025 are converted when the column shows the order of day and month. If every date fits both orders, the column stays text and the import says so. Export dates as YYYY-MM-DD to avoid this.
- **Links** between tables, such as `customer_id` to `customers`, are declared only when every value exists in the other file. Otherwise the import says how many are missing.
- **Empty cells**, `N/A`, `NaN` and `null` become empty values.

## Newer copies

**Replace** puts new data in an uploaded database and removes the old copy. Your words, descriptions, filters and saved questions stay. For a database made from several files, choose all of them again.

If the tables changed, your setup is kept when all of it still fits. Otherwise it is paused until you review it in Schema Explorer. A file that shares no table with the old one is refused.
