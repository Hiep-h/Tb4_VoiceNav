// Điền 2 giá trị của project Supabase (Project Settings → API Keys).
// Publishable key được phép công khai (mọi quyền nằm ở RLS). KHÔNG dán secret / service_role key.
window.TB4_CONFIG = {
  SUPABASE_URL: 'https://<project>.supabase.co',
  SUPABASE_KEY: 'sb_publishable_...',
  ROBOT_ID: 'r1',            // robot hiện trên bản đồ của đơn
};
