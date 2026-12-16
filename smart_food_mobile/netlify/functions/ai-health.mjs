// Public template: replace YOUR_NETLIFY_SITE with your own private Netlify site name.
const v916CloudOriginAllowed = origin => /^https:\/\/(?:[0-9a-f]{24}--)?YOUR_NETLIFY_SITE[.]netlify[.]app$/.test(origin);
export const config = {path:'/.netlify/functions/ai-health',method:'GET',rateLimit:{windowLimit:3,windowSize:60,aggregateBy:['ip','domain']}};
export default async (req,context) => {
  if (!context?.user?.id || req.method !== 'GET' || !v916CloudOriginAllowed(new URL(req.url).origin)) {
    return Response.json({error:'請先登入本專案 Netlify 私人網站'},{status:403,headers:{'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}});
  }
const key = (process.env.GEMINI_API_KEY || '').trim(); const headers = {'Cache-Control':'no-store'}; if (!key || key === 'DISABLED') return Response.json({ok:true,keyConfigured:false},{headers}); try { const r = await fetch('https://generativelanguage.googleapis.com/v1beta/models',{headers:{'x-goog-api-key':key},signal:AbortSignal.timeout(10000)}); return Response.json({ok:true,keyConfigured:true,geminiConnected:r.ok,geminiStatus:r.status},{headers}); } catch { return Response.json({ok:true,keyConfigured:true,geminiConnected:false,error:'NETWORK_ERROR'},{headers}); } };
