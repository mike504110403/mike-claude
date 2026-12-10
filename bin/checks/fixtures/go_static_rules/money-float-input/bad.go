package request

type ModifyReq struct {
	UserId int64   `json:"userId"`
	Amount float64 `json:"amount"`
}
