package request

type ModifyReq struct {
	UserId int64           `json:"userId"`
	Amount decimal.Decimal `json:"amount"`
}
