"""
Mô hình hồi quy dạng bảng cho bài toán XCO2 → CO2 (chuyển từ dl_xco2_baocao.py).
  - MLP            : 3 lớp ẩn 64-32-16, ReLU, dừng sớm, trung bình nhiều seed (sklearn)
  - ResMLP         : 2 khối dư, LayerNorm, GELU, Dropout 0,1, Huber loss, AdamW (PyTorch)
  - FT-Transformer : token hoá từng biến + 2 lớp Transformer d=32, 4 đầu chú ý (PyTorch)
Tất cả đều nhỏ (< 30 nghìn tham số), chạy được trên CPU; đối tượng pickle được → lưu bằng joblib.
"""
import warnings
from typing import List

import numpy as np
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

SEEDS = [0, 1, 2, 3, 4]
warnings.filterwarnings("ignore", message=".*enable_nested_tensor.*")


class MLPEnsemble:
    def __init__(self, seeds: List[int] = SEEDS):
        self.seeds = seeds

    def fit(self, Xa, y):
        self.ym, self.ys = float(np.mean(y)), float(np.std(y) + 1e-9)
        self.models = [make_pipeline(StandardScaler(), MLPRegressor(
            hidden_layer_sizes=(64, 32, 16), activation="relu", alpha=1e-3, learning_rate_init=1e-3,
            max_iter=2000, early_stopping=True, validation_fraction=0.15, n_iter_no_change=50,
            random_state=s)).fit(Xa, (y - self.ym) / self.ys) for s in self.seeds]
        return self

    def predict(self, Xa):
        return np.mean([m.predict(Xa) for m in self.models], axis=0) * self.ys + self.ym

    @property
    def n_params(self):
        m = self.models[0][-1]
        return int(sum(w.size for w in m.coefs_) + sum(b.size for b in m.intercepts_))


try:  # PyTorch là tuỳ chọn; lớp mạng phải ở cấp module để pickle/joblib lưu được
    import torch
    import torch.nn as nn

    class ResMLPNet(nn.Module):
        def __init__(self, d_in, width=64, blocks=2, p=0.1):
            super().__init__()
            self.inp = nn.Linear(d_in, width)
            self.blocks = nn.ModuleList([nn.Sequential(nn.LayerNorm(width), nn.Linear(width, width), nn.GELU(),
                                                       nn.Dropout(p), nn.Linear(width, width)) for _ in range(blocks)])
            self.out = nn.Sequential(nn.LayerNorm(width), nn.GELU(), nn.Linear(width, 1))

        def forward(self, x):
            h = self.inp(x)
            for b in self.blocks:
                h = h + b(h)
            return self.out(h).squeeze(-1)

    class FTTransformerNet(nn.Module):
        """Feature Tokenizer + Transformer (Gorishniy et al., 2021), phiên bản nhỏ."""

        def __init__(self, d_in, d=32, heads=4, layers=2, p=0.1):
            super().__init__()
            self.w = nn.Parameter(torch.randn(d_in, d) * 0.1)
            self.b = nn.Parameter(torch.zeros(d_in, d))
            self.cls = nn.Parameter(torch.zeros(1, 1, d))
            enc = nn.TransformerEncoderLayer(d, heads, dim_feedforward=2 * d, dropout=p, batch_first=True,
                                             norm_first=True, activation="gelu")
            self.tr = nn.TransformerEncoder(enc, layers)
            self.head = nn.Sequential(nn.LayerNorm(d), nn.GELU(), nn.Linear(d, 1))

        def forward(self, x):
            tok = x.unsqueeze(-1) * self.w + self.b
            tok = torch.cat([self.cls.expand(len(x), -1, -1), tok], 1)
            return self.head(self.tr(tok)[:, 0]).squeeze(-1)

    TORCH_OK = True
except Exception:  # pragma: no cover
    TORCH_OK = False


class TorchEnsemble:
    """Trung bình nhiều seed; mỗi seed: chuẩn hoá, tách 15% làm tập dừng sớm, Huber loss, AdamW."""

    def __init__(self, arch: str, seeds: List[int] = SEEDS, lr: float = 2e-3, wd: float = 1e-3,
                 epochs: int = 400, patience: int = 40):
        self.arch, self.seeds, self.lr, self.wd = arch, seeds, lr, wd
        self.epochs, self.patience = epochs, patience

    def fit(self, Xa, y):
        if not TORCH_OK:
            raise RuntimeError("Chưa cài PyTorch – không chạy được ResMLP / FT-Transformer")
        y = np.asarray(y, dtype=float)
        self.sx = StandardScaler().fit(Xa)
        self.ym, self.ys = float(y.mean()), float(y.std() + 1e-9)
        Xs = self.sx.transform(Xa).astype(np.float32)
        ys = ((y - self.ym) / self.ys).astype(np.float32)
        self.nets = []
        for s in self.seeds:
            torch.manual_seed(s)
            rng = np.random.default_rng(s)
            idx = rng.permutation(len(ys))
            nv = max(5, int(0.15 * len(ys)))
            va, tr = idx[:nv], idx[nv:]
            net = ResMLPNet(Xs.shape[1]) if self.arch == "ResMLP" else FTTransformerNet(Xs.shape[1])
            self.n_params = int(sum(p.numel() for p in net.parameters()))
            opt = torch.optim.AdamW(net.parameters(), lr=self.lr, weight_decay=self.wd)
            lossf = nn.HuberLoss(delta=1.0)
            Xt, yt = torch.from_numpy(Xs[tr]), torch.from_numpy(ys[tr])
            Xv, yv = torch.from_numpy(Xs[va]), torch.from_numpy(ys[va])
            best, best_state, wait = np.inf, None, 0
            for _ in range(self.epochs):
                net.train()
                perm = torch.randperm(len(tr))
                for k in range(0, len(tr), 64):
                    b = perm[k:k + 64]
                    opt.zero_grad()
                    loss = lossf(net(Xt[b]), yt[b])
                    loss.backward()
                    opt.step()
                net.eval()
                with torch.no_grad():
                    lv = lossf(net(Xv), yv).item()
                if lv < best - 1e-5:
                    best, wait = lv, 0
                    best_state = {k: v.clone() for k, v in net.state_dict().items()}
                else:
                    wait += 1
                    if wait >= self.patience:
                        break
            if best_state is not None:
                net.load_state_dict(best_state)
            net.eval()
            self.nets.append(net)
        return self

    def predict(self, Xa):
        Xs = torch.from_numpy(self.sx.transform(Xa).astype(np.float32))
        with torch.no_grad():
            return np.mean([n(Xs).numpy() for n in self.nets], axis=0) * self.ys + self.ym
