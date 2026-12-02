import numpy as np
from sklearn.linear_model import ElasticNet
from sklearn.model_selection import GridSearchCV, KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .records import matrix, prepare


def fit(rows):
    train, calibration, holdout, pending = prepare(rows)
    estimator = make_pipeline(StandardScaler(), ElasticNet(max_iter=5000))
    model = GridSearchCV(estimator, {"elasticnet__alpha":[.01,.05,.15,.30],
                                    "elasticnet__l1_ratio":[.2,.55,.9]},
                         scoring="neg_mean_absolute_error",cv=KFold(4,shuffle=True,random_state=37))
    model.fit(matrix(train), [row["usable"] for row in train])

    def predict(data):
        limits = [row["clear"] for row in data]
        return np.clip(model.predict(matrix(data)), 0, limits)

    residuals = np.abs(np.array([row["usable"] for row in calibration]) - predict(calibration))
    margin = float(np.quantile(residuals, .9, method="higher"))
    hold_residuals = np.abs(np.array([row["usable"] for row in holdout]) - predict(holdout))
    return pending, predict(pending), margin, {
        "留出 MAE（分钟）":float(hold_residuals.mean()),
        "留出双侧带覆盖率":float((hold_residuals<=margin).mean()),
        "校准绝对残差缓冲（分钟）":margin,
        "弹性网正则系数":float(model.best_params_["elasticnet__alpha"]),
    }
